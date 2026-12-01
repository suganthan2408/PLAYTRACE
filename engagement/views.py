from pathlib import Path
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from admin.models import BugReport, Game, PatchNote
from admin.notifications import notify_user
from admin.workflow import record_audit
from engagement.ai import AIConfigurationError, AIProviderError, complete_chat
from engagement.forms import (
    CompatibilityReportForm,
    GameIncidentForm,
    PlaytestCampaignForm,
    RoadmapItemForm,
)
from engagement.models import (
    Achievement,
    AIRequestLog,
    CompatibilityReport,
    GameIncident,
    PlaytestApplication,
    PlaytestCampaign,
    Quest,
    QuestProgress,
    RoadmapItem,
    RoadmapVote,
    UserAchievement,
    XPEvent,
)
from engagement.permissions import can_manage_game
from engagement.services import quest_period_start, user_level, user_xp
from user.models import User


def _notify_incident_stakeholders(incident, title, message, exclude_user=None):
    recipient_ids = set(
        incident.game.bugs.exclude(developer__isnull=True)
        .values_list("developer_id", flat=True)
    )
    if incident.game.created_by_id:
        recipient_ids.add(incident.game.created_by_id)
    recipient_ids.update(
        User.objects.filter(role=User.Role.ADMIN, is_active=True)
        .values_list("pk", flat=True)
    )
    recipients = User.objects.filter(pk__in=recipient_ids, is_active=True)
    if exclude_user is not None:
        recipients = recipients.exclude(pk=exclude_user.pk)
    for recipient in recipients:
        notify_user(recipient, title, message)


def _campaign_is_open(campaign):
    now = timezone.now()
    return (
        campaign.status == PlaytestCampaign.Status.OPEN
        and (not campaign.opens_at or campaign.opens_at <= now)
        and (not campaign.closes_at or campaign.closes_at >= now)
    )


@login_required
def progress(request):
    total_xp = user_xp(request.user)
    active_quests = Quest.objects.filter(is_active=True)
    quest_rows = []
    for quest in active_quests:
        period_start = quest_period_start(quest)
        progress_record = QuestProgress.objects.filter(
            user=request.user, quest=quest, period_start=period_start,
        ).first()
        quest_rows.append({"quest": quest, "progress": progress_record})
    return render(request, "engagement/progress.html", {
        "total_xp": total_xp,
        "level": user_level(total_xp),
        "events": XPEvent.objects.filter(user=request.user)[:25],
        "quests": quest_rows,
        "achievements": UserAchievement.objects.filter(
            user=request.user,
        ).select_related("achievement"),
    })


def leaderboard(request):
    from django.contrib.auth import get_user_model
    user_model = get_user_model()
    ranked = (
        user_model.objects.annotate(total_xp=Sum("xp_events__points"))
        .filter(total_xp__gt=0)
        .order_by("-total_xp", "username")[:50]
    )
    rankings = [
        {"user": player, "total_xp": player.total_xp, "level": user_level(player.total_xp)}
        for player in ranked
    ]
    return render(request, "engagement/leaderboard.html", {"rankings": rankings})


def playtest_list(request):
    now = timezone.now()
    campaigns = PlaytestCampaign.objects.filter(status=PlaytestCampaign.Status.OPEN).filter(
        Q(opens_at__isnull=True) | Q(opens_at__lte=now),
        Q(closes_at__isnull=True) | Q(closes_at__gte=now),
    ).select_related("game", "created_by", "build")
    applications = {}
    if request.user.is_authenticated:
        applications = {
            application.campaign_id: application
            for application in PlaytestApplication.objects.filter(
                user=request.user, campaign__in=campaigns,
            )
        }
    return render(request, "engagement/playtest_list.html", {
        "campaigns": campaigns,
        "applications": applications,
    })


@login_required
def playtest_create(request):
    form = PlaytestCampaignForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        campaign = form.save(commit=False)
        campaign.created_by = request.user
        campaign.save()
        messages.success(request, "Playtest campaign created.")
        return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
    return render(request, "engagement/playtest_form.html", {"form": form})


@login_required
def playtest_edit(request, campaign_id):
    campaign = get_object_or_404(
        PlaytestCampaign.objects.select_related("game"),
        pk=campaign_id,
    )
    if not can_manage_game(request.user, campaign.game):
        raise PermissionDenied
    form = PlaytestCampaignForm(
        request.POST or None, user=request.user, instance=campaign,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Playtest campaign updated.")
        return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
    return render(request, "engagement/playtest_form.html", {
        "form": form,
        "campaign": campaign,
    })


@login_required
def playtest_detail(request, campaign_id):
    campaign = get_object_or_404(
        PlaytestCampaign.objects.select_related("game", "build", "created_by"),
        pk=campaign_id,
    )
    manager = can_manage_game(request.user, campaign.game)
    if campaign.status == PlaytestCampaign.Status.DRAFT and not manager:
        raise PermissionDenied
    application = PlaytestApplication.objects.filter(
        campaign=campaign, user=request.user,
    ).first()
    applications = campaign.applications.select_related("user") if manager else None
    approved_count = campaign.applications.filter(
        status=PlaytestApplication.Status.APPROVED,
    ).count()
    return render(request, "engagement/playtest_detail.html", {
        "campaign": campaign,
        "manager": manager,
        "application": application,
        "applications": applications,
        "approved_count": approved_count,
        "is_open": _campaign_is_open(campaign),
    })


@login_required
@require_POST
def playtest_apply(request, campaign_id):
    with transaction.atomic():
        campaign = get_object_or_404(
            PlaytestCampaign.objects.select_for_update().select_related("game"),
            pk=campaign_id,
        )
        if not _campaign_is_open(campaign):
            raise PermissionDenied
        if campaign.created_by_id == request.user.pk:
            raise PermissionDenied
        approved_count = campaign.applications.filter(
            status=PlaytestApplication.Status.APPROVED,
        ).count()
        if approved_count >= campaign.max_testers:
            messages.error(request, "This playtest has reached its tester limit.")
            return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
        PlaytestApplication.objects.get_or_create(campaign=campaign, user=request.user)
    messages.success(request, "Your playtest access request was sent.")
    return redirect("engagement:playtest_detail", campaign_id=campaign.pk)


@login_required
@require_POST
def playtest_review(request, campaign_id, application_id):
    with transaction.atomic():
        campaign = get_object_or_404(
            PlaytestCampaign.objects.select_for_update().select_related("game"),
            pk=campaign_id,
        )
        if not can_manage_game(request.user, campaign.game):
            raise PermissionDenied
        application = get_object_or_404(
            PlaytestApplication, pk=application_id, campaign=campaign,
        )
        decision = request.POST.get("decision")
        if decision not in {
            PlaytestApplication.Status.APPROVED,
            PlaytestApplication.Status.REJECTED,
            PlaytestApplication.Status.REVOKED,
        }:
            messages.error(request, "Choose a valid application decision.")
            return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
        allowed_decisions = {
            PlaytestApplication.Status.REQUESTED: {
                PlaytestApplication.Status.APPROVED,
                PlaytestApplication.Status.REJECTED,
            },
            PlaytestApplication.Status.APPROVED: {
                PlaytestApplication.Status.REVOKED,
            },
        }
        if decision not in allowed_decisions.get(application.status, set()):
            messages.error(request, "This playtest request can no longer be changed.")
            return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
        if decision == PlaytestApplication.Status.APPROVED:
            approved_count = campaign.applications.filter(
                status=PlaytestApplication.Status.APPROVED,
            ).exclude(pk=application.pk).count()
            if approved_count >= campaign.max_testers:
                messages.error(request, "The playtest tester limit has been reached.")
                return redirect("engagement:playtest_detail", campaign_id=campaign.pk)
        application.status = decision
        application.reviewed_by = request.user
        application.reviewed_at = timezone.now()
        feedback = request.POST.get("feedback", "").strip()[:2000]
        application.feedback = feedback
        application.save(update_fields=("status", "reviewed_by", "reviewed_at", "feedback"))
        decision_label = {
            PlaytestApplication.Status.APPROVED: "approved",
            PlaytestApplication.Status.REJECTED: "rejected",
            PlaytestApplication.Status.REVOKED: "revoked",
        }[decision]
        notify_user(
            application.user,
            f"Playtest access {decision_label}: {campaign.title}",
            (
                f"Your access request for {campaign.title} was {decision_label}."
                + (f" Feedback: {feedback}" if feedback else "")
            ),
        )
        record_audit(
            request.user,
            "playtest_application_review",
            "playtest_application",
            application.pk,
            f"Campaign {campaign.pk}: {decision}",
        )
    return redirect("engagement:playtest_detail", campaign_id=campaign.pk)


@login_required
def playtest_build_download(request, campaign_id):
    campaign = get_object_or_404(
        PlaytestCampaign.objects.select_related("game", "build"),
        pk=campaign_id,
    )
    has_access = can_manage_game(request.user, campaign.game) or (
        PlaytestApplication.objects.filter(
            campaign=campaign,
            user=request.user,
            status=PlaytestApplication.Status.APPROVED,
        ).exists()
    )
    if not has_access:
        raise PermissionDenied
    build = campaign.build
    if build.status != "APPROVED" or not build.artifact:
        raise Http404("The approved build artifact is unavailable.")
    return FileResponse(
        build.artifact.open("rb"),
        as_attachment=True,
        filename=Path(build.artifact.name).name,
    )


def roadmap(request, game_slug):
    game = get_object_or_404(Game.objects.published(), slug=game_slug)
    items = game.roadmap_items.annotate(vote_count=Count("votes")).order_by(
        "-vote_count", "-created_at",
    )
    voted_ids = set()
    if request.user.is_authenticated:
        voted_ids = set(
            RoadmapVote.objects.filter(
                user=request.user, item__game=game,
            ).values_list("item_id", flat=True)
        )
    form = RoadmapItemForm()
    if request.method == "POST":
        if not request.user.is_authenticated:
            raise PermissionDenied
        form = RoadmapItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.game = game
            item.author = request.user
            item.save()
            messages.success(request, "Your roadmap suggestion was added.")
            return redirect("engagement:roadmap", game_slug=game.slug)
    return render(request, "engagement/roadmap.html", {
        "game": game,
        "items": items,
        "voted_ids": voted_ids,
        "form": form,
        "manager": can_manage_game(request.user, game),
        "statuses": RoadmapItem.Status.choices,
    })


@login_required
@require_POST
def roadmap_vote(request, item_id):
    item = get_object_or_404(
        RoadmapItem.objects.select_related("game"),
        pk=item_id,
        game__is_published=True,
        game__is_archived=False,
    )
    if item.status == RoadmapItem.Status.DECLINED:
        raise PermissionDenied
    vote, created = RoadmapVote.objects.get_or_create(item=item, user=request.user)
    if not created:
        vote.delete()
    return redirect("engagement:roadmap", game_slug=item.game.slug)


@login_required
@require_POST
def roadmap_update_status(request, item_id):
    item = get_object_or_404(RoadmapItem.objects.select_related("game"), pk=item_id)
    if not can_manage_game(request.user, item.game):
        raise PermissionDenied
    status = request.POST.get("status", "")
    if status not in RoadmapItem.Status.values:
        messages.error(request, "Choose a valid roadmap status.")
    else:
        item.status = status
        item.save(update_fields=("status", "updated_at"))
    return redirect("engagement:roadmap", game_slug=item.game.slug)


def game_health(request, game_slug):
    game = get_object_or_404(Game.objects.published(), slug=game_slug)
    form = GameIncidentForm()
    if request.method == "POST":
        if not request.user.is_authenticated:
            raise PermissionDenied
        form = GameIncidentForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                incident = form.save(commit=False)
                incident.game = game
                incident.reported_by = request.user
                incident.save()
                _notify_incident_stakeholders(
                    incident,
                    f"Incident reported: {incident.title}",
                    f"{request.user.username} reported a {incident.get_severity_display().lower()} incident for {game.title}.",
                    exclude_user=request.user,
                )
                record_audit(
                    request.user,
                    "incident_reported",
                    "game_incident",
                    incident.pk,
                    f"{game.title}: {incident.title}",
                )
            messages.success(request, "The game incident has been reported.")
            return redirect("engagement:game_health", game_slug=game.slug)
    outcomes = game.compatibility_reports.values("platform", "outcome").annotate(
        reports=Count("pk"),
    ).order_by("platform", "outcome")
    return render(request, "engagement/game_health.html", {
        "game": game,
        "incidents": game.incidents.all(),
        "compatibility": outcomes,
        "form": form,
        "manager": can_manage_game(request.user, game),
        "incident_statuses": GameIncident.Status.choices,
    })


@login_required
@require_POST
def compatibility_submit(request, game_slug):
    game = get_object_or_404(Game.objects.published(), slug=game_slug)
    form = CompatibilityReportForm(request.POST)
    if form.is_valid():
        report, _ = CompatibilityReport.objects.update_or_create(
            game=game,
            user=request.user,
            platform=form.cleaned_data["platform"].strip()[:80],
            defaults={
                "outcome": form.cleaned_data["outcome"],
                "accessibility_notes": form.cleaned_data["accessibility_notes"],
            },
        )
        messages.success(request, "Your compatibility report was saved.")
    else:
        messages.error(request, "Correct the compatibility report and try again.")
    return redirect("engagement:game_health", game_slug=game.slug)


@login_required
@require_POST
def incident_update(request, incident_id):
    incident = get_object_or_404(
        GameIncident.objects.select_related("game"), pk=incident_id,
    )
    if not can_manage_game(request.user, incident.game):
        raise PermissionDenied
    status = request.POST.get("status", "")
    if status not in GameIncident.Status.values:
        messages.error(request, "Choose a valid incident status.")
        return redirect("engagement:game_health", game_slug=incident.game.slug)
    previous_status = incident.status
    if previous_status == status:
        return redirect("engagement:game_health", game_slug=incident.game.slug)
    incident.status = status
    if status == GameIncident.Status.RESOLVED:
        incident.resolved_at = incident.resolved_at or timezone.now()
    else:
        incident.resolved_at = None
    with transaction.atomic():
        incident.save(update_fields=("status", "resolved_at", "updated_at"))
        record_audit(
            request.user,
            "incident_status",
            "game_incident",
            incident.pk,
            f"{previous_status} -> {status}",
        )
        if incident.reported_by_id and incident.reported_by_id != request.user.pk:
            notify_user(
                incident.reported_by,
                f"Incident update: {incident.title}",
                f"The status of your incident for {incident.game.title} changed to {incident.get_status_display()}.",
            )
    return redirect("engagement:game_health", game_slug=incident.game.slug)


@login_required
def ai_assistant(request):
    result = ""
    error = ""
    status_code = 200
    if request.method == "POST":
        task = request.POST.get("task", "")
        if task not in {"assistant", "summarize_bug", "duplicates", "patch_notes"}:
            error = "Choose a supported AI task."
            status_code = 400
        elif request.POST.get("ai_consent") != "yes":
            error = "Confirm that the selected content may be sent to the configured AI provider."
            status_code = 400
        elif AIRequestLog.objects.filter(
            user=request.user,
            created_at__gte=timezone.now() - timedelta(hours=1),
        ).count() >= 20:
            error = "AI usage limit reached. Try again later."
            status_code = 429
        else:
            try:
                task_content = ""
                system_prompt = (
                    "You are PlayTrace's gaming support assistant. Be concise, factual, "
                    "and do not invent product behavior."
                )
                if task == "assistant":
                    game = get_object_or_404(
                        Game.objects.published(),
                        slug=request.POST.get("game_slug", ""),
                    )
                    question = request.POST.get("prompt", "").strip()[:2000]
                    if not question:
                        raise ValueError("Enter a question for the assistant.")
                    task_content = (
                        f"Published game: {game.title}\n"
                        f"Description: {game.description[:2000]}\n"
                        f"Requirements: {game.system_requirements[:1000]}\n"
                        f"Player question: {question}"
                    )
                elif task == "summarize_bug":
                    bug_id = request.POST.get("bug_id", "")
                    bug = get_object_or_404(
                        BugReport.objects.select_related("game", "developer"),
                        pk=bug_id,
                    )
                    allowed = (
                        bug.reporter_id == request.user.pk
                        or request.user.role == "ADMIN"
                        or bug.developer_id == request.user.pk
                    )
                    if not allowed:
                        raise PermissionDenied
                    task_content = (
                        f"Summarize this bug for a developer. Do not include personal data.\n"
                        f"Game: {bug.game.title}\nTitle: {bug.title}\n"
                        f"Description: {bug.description[:2000]}\n"
                        f"Expected: {bug.expected_behavior[:1000]}\n"
                        f"Actual: {bug.actual_behavior[:1000]}\n"
                        f"Reproduction: {bug.reproduction_steps[:1500]}"
                    )
                elif task == "duplicates":
                    game = get_object_or_404(
                        Game.objects.published(),
                        slug=request.POST.get("game_slug", ""),
                    )
                    if request.user.role not in {"ADMIN", "DEVELOPER"} or not can_manage_game(request.user, game):
                        raise PermissionDenied
                    title = request.POST.get("title", "").strip()[:160]
                    description = request.POST.get("description", "").strip()[:1200]
                    if not title or not description:
                        raise ValueError("Provide both a report title and description.")
                    existing = BugReport.objects.filter(game=game).exclude(
                        status=BugReport.Status.CLOSED,
                    ).order_by("-created_at").values(
                        "reference", "title", "status",
                    )[:10]
                    candidates = "\n".join(
                        f"{item['reference']}: {item['title']} ({item['status']})"
                        for item in existing
                    )
                    task_content = (
                        f"New report: {title}\n{description}\n"
                        f"Potential existing issues (reference, title, status only):\n{candidates}\n"
                        "Identify possible duplicates by reference and explain uncertainty."
                    )
                else:
                    game = get_object_or_404(
                        Game.objects.published(),
                        slug=request.POST.get("game_slug", ""),
                    )
                    notes = PatchNote.objects.filter(
                        release__game=game,
                        release__status="PUBLISHED",
                        is_published=True,
                    ).order_by("-published_at").values_list("title", "content")[:20]
                    note_text = "\n".join(f"{title}: {content[:1200]}" for title, content in notes)
                    if not note_text:
                        raise ValueError("This game has no published patch notes to summarize.")
                    task_content = f"Summarize these published patch notes for players:\n{note_text}"
                AIRequestLog.objects.create(user=request.user, task=task)
                result = complete_chat(system_prompt, task_content)
            except ValueError as exc:
                error = str(exc)
                status_code = 400
            except AIConfigurationError as exc:
                error = str(exc)
                status_code = 503
            except AIProviderError as exc:
                error = str(exc)
                status_code = 502

    bugs = BugReport.objects.select_related("game").order_by("-created_at")
    if request.user.role != "ADMIN":
        bugs = bugs.filter(Q(reporter=request.user) | Q(developer=request.user))
    return render(request, "engagement/ai_assistant.html", {
        "result": result,
        "error": error,
        "status_code": status_code,
        "games": Game.objects.published(),
        "bugs": bugs,
    }, status=status_code)
