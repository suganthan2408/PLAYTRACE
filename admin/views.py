from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.http import FileResponse


from admin.forms import (
    AccountForm,
    BugTriageForm,
    CommentForm,
    GameForm,
    PatchNoteForm,
    QAReviewForm,
    ReleaseForm,
    ScreenshotForm,
)
from admin.models import (
    AuditLog,
    BugActivity,
    BugReport,
    Build,
    FixSubmission,
    Game,
    GameScreenshot,
    Notification,
    PatchNote,
    QAReview,
    Release,
)
from django.core.paginator import Paginator
from admin.notifications import notify_bug_comment, notify_user
from admin.workflow import record_audit
from payments.models import PaymentTransaction
from user.models import User
from engagement.services import record_activity
from streams.services import (
    NativeStreamingServiceError,
    remove_native_path,
    remove_native_stream,
)


def admin_required(view):
    @login_required
    def wrapped(request, *args, **kwargs):
        if request.user.role != User.Role.ADMIN:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


@admin_required
def dashboard(request):
    return render(request, "admin/dashboard.html", {
        "user_count": User.objects.count(),
        "published_game_count": Game.objects.filter(is_published=True).count(),
        "open_bug_count": BugReport.objects.exclude(
            status__in=(BugReport.Status.VERIFIED, BugReport.Status.CLOSED),
        ).count(),
        "critical_bug_count": BugReport.objects.filter(
            severity=BugReport.Severity.CRITICAL,
        ).exclude(
            status__in=(BugReport.Status.VERIFIED, BugReport.Status.CLOSED),
        ).count(),
        "build_count": Build.objects.count(),
        "release_count": Release.objects.count(),
    })


@admin_required
def payment_transactions(request):
    status_filter = request.GET.get("status", "")
    valid_statuses = {value for value, _ in PaymentTransaction.Status.choices}
    payments = PaymentTransaction.objects.select_related("user", "game")
    if status_filter in valid_statuses:
        payments = payments.filter(status=status_filter)
    else:
        status_filter = ""
    return render(request, "admin/payment_transactions.html", {
        "payments": payments,
        "status_filter": status_filter,
        "status_choices": PaymentTransaction.Status.choices,
    })


@admin_required
def game_list(request):
    games = Game.objects.annotate(
        bug_count=Count("bugs", distinct=True),
        owner_count=Count("owners", distinct=True),
    )
    return render(request, "admin/game_list.html", {"games": games})


@admin_required
def game_create(request):
    form = GameForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        game = form.save(commit=False)
        game.created_by = request.user
        game.save()
        record_audit(request.user, "game_create", "game", game.pk, game.title)
        messages.success(request, "Game created.")
        return redirect("playtrace_admin:game_list")
    return render(request, "admin/game_form.html", {"form": form, "heading": "Add game"})


@admin_required
def game_edit(request, game_id):
    game = get_object_or_404(Game, pk=game_id)
    form = GameForm(request.POST or None, request.FILES or None, instance=game)
    if request.method == "POST" and form.is_valid():
        form.save()
        record_audit(request.user, "game_edit", "game", game.pk, game.title)
        messages.success(request, "Game updated.")
        return redirect("playtrace_admin:game_list")
    return render(request, "admin/game_form.html", {"form": form, "heading": "Edit game", "game": game})


@admin_required
def game_detail(request, game_id):
    game = get_object_or_404(Game.objects.prefetch_related("bugs", "releases"), pk=game_id)
    return render(request, "admin/game_detail.html", {"game": game})


@admin_required
@require_POST
def game_delete(request, game_id):
    game = get_object_or_404(Game, pk=game_id)
    deleted_id, title = game.pk, game.title
    try:
        with transaction.atomic():
            game.delete()
            record_audit(request.user, "game_delete", "game", deleted_id, title)
        messages.success(request, "Game deleted.")
    except ProtectedError:
        messages.error(request, "This game has ownership, bug, build, or release history; unpublish it instead.")
    return redirect("playtrace_admin:game_list")


@admin_required
def user_list(request):
    users = User.objects.all().order_by("username")
    search = request.GET.get("q", "").strip()
    if search:
        users = users.filter(
            Q(username__icontains=search) | Q(email__icontains=search)
            | Q(first_name__icontains=search) | Q(last_name__icontains=search)
        )
    return render(request, "admin/user_list.html", {"users": users, "search": search})


@admin_required
def user_detail(request, user_id):
    account = get_object_or_404(User, pk=user_id)
    return render(request, "admin/user_detail.html", {
        "account": account,
        "assigned_bug_count": account.assigned_bugs.count(),
        "reported_bug_count": account.bug_reports.count(),
    })


@admin_required
def user_edit(request, user_id):
    account = get_object_or_404(User, pk=user_id)
    form = AccountForm(request.POST or None, instance=account)
    if request.method == "POST" and form.is_valid():
        if account.is_superuser and form.cleaned_data["role"] != User.Role.ADMIN:
            form.add_error("role", "A superuser's PlayTrace role cannot be changed here.")
        elif account.is_superuser and not form.cleaned_data["is_active"]:
            form.add_error("is_active", "A Django superuser cannot be deactivated here.")
        elif account.pk == request.user.pk and not form.cleaned_data["is_active"]:
            form.add_error("is_active", "You cannot deactivate your own account.")
        elif (
            account.role == User.Role.ADMIN
            and (
                form.cleaned_data["role"] != User.Role.ADMIN
                or not form.cleaned_data["is_active"]
            )
            and User.objects.filter(role=User.Role.ADMIN, is_active=True).count() <= 1
        ):
            form.add_error("role", "The last active administrator cannot be demoted or deactivated.")
        if not form.errors:
            form.save()
            record_audit(
                request.user, "user_edit", "user", account.pk,
                f"role={form.cleaned_data['role']} active={form.cleaned_data['is_active']}",
            )
            messages.success(request, "Account updated.")
            return redirect("playtrace_admin:user_list")
    return render(request, "admin/user_form.html", {"form": form, "account": account})


@admin_required
def developer_list(request):
    developers = User.objects.filter(role=User.Role.DEVELOPER).annotate(
        assigned_count=Count("assigned_bugs", filter=Q(
            assigned_bugs__status__in=(
                BugReport.Status.REPORTED,
                BugReport.Status.TRIAGED,
                BugReport.Status.IN_PROGRESS,
                BugReport.Status.FIX_SUBMITTED,
            ),
        )),
    ).order_by("username")
    return render(request, "admin/developer_list.html", {"developers": developers})


@admin_required
def bug_list(request):
    bugs = BugReport.objects.select_related("game", "reporter", "developer")
    search = request.GET.get("q", "").strip()
    if search:
        bugs = bugs.filter(
            Q(title__icontains=search) | Q(reference__icontains=search)
            | Q(description__icontains=search)
        )
    for field in ("status", "severity", "priority", "developer_id"):
        value = request.GET.get(field, "").strip()
        if value:
            bugs = bugs.filter(**{field: value})
    game_id = request.GET.get("game_id", "").strip()
    if game_id.isdigit():
        bugs = bugs.filter(game_id=int(game_id))
    page = Paginator(bugs, 20).get_page(request.GET.get("page"))
    return render(request, "admin/bug_list.html", {
        "bugs": page,
        "search": search,
        "statuses": BugReport.Status.choices,
        "severities": BugReport.Severity.choices,
        "priorities": BugReport.Priority.choices,
        "developers": User.objects.filter(role=User.Role.DEVELOPER, is_active=True),
    })


@admin_required
def bug_detail(request, bug_id):
    bug = get_object_or_404(
        BugReport.objects.select_related("game", "reporter", "developer").prefetch_related(
            "activities", "fix_submissions__builds__reviews",
        ),
        pk=bug_id,
    )
    form = BugTriageForm(request.POST or None, instance=bug)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            old_values = BugReport.objects.filter(pk=bug.pk).values(
                "developer_id", "status", "severity", "priority",
            ).get()
            updated = form.save()
            changed_fields = [
                field for field, old_value in old_values.items()
                if old_value != getattr(updated, field)
            ]
            if old_values["developer_id"] != updated.developer_id:
                BugActivity.objects.create(
                    bug=updated, actor=request.user,
                    message=f"Assigned to {updated.developer or 'unassigned'}.",
                )
                if updated.developer_id:
                    notify_user(
                        updated.developer,
                        f"Bug assigned: {updated.title}",
                        f"You are now assigned to a report for {updated.game.title}.",
                        bug=updated,
                    )
            if old_values["status"] != updated.status:
                BugActivity.objects.create(
                    bug=updated, actor=request.user,
                    message=f"Status changed from {old_values['status']} to {updated.status}.",
                )
                if updated.reporter_id:
                    notify_user(
                        updated.reporter,
                        f"Bug update: {updated.title}",
                        f"The status of your report is now {updated.get_status_display()}.",
                        bug=updated,
                    )
            if changed_fields:
                record_audit(
                    request.user,
                    "bug_triage",
                    "bug",
                    updated.pk,
                    ", ".join(
                        f"{field}={getattr(updated, field)}"
                        for field in changed_fields
                    ),
                )
        messages.success(request, "Bug triage saved.")
        return redirect("playtrace_admin:bug_detail", bug_id=updated.pk)
    return render(request, "admin/bug_detail.html", {"bug": bug, "form": form})


@admin_required
def build_list(request):
    builds = Build.objects.select_related("game", "bug", "submitter", "reviewed_by")
    page = Paginator(builds, 20).get_page(request.GET.get("page"))
    return render(request, "admin/build_list.html", {"builds": page})


@admin_required
def build_detail(request, build_id):
    build = get_object_or_404(
        Build.objects.select_related("game", "bug", "submitter", "fix_submission").prefetch_related("reviews"),
        pk=build_id,
    )
    form = QAReviewForm(request.POST or None)
    if request.method == "POST":
        if build.submitter_id == request.user.pk:
            raise PermissionDenied
        if build.status != Build.Status.SUBMITTED:
            messages.error(request, "Only builds awaiting QA can be reviewed.")
        elif form.is_valid():
            decision = form.cleaned_data["decision"]
            feedback = form.cleaned_data["feedback"]
            if decision == QAReview.Decision.FAIL and not feedback.strip():
                form.add_error("feedback", "Feedback is required when a build fails QA.")
            else:
                with transaction.atomic():
                    QAReview.objects.create(
                        build=build,
                        reviewer=request.user,
                        decision=decision,
                        feedback=feedback,
                    )
                    build.status = (
                        Build.Status.APPROVED if decision == QAReview.Decision.PASS
                        else Build.Status.REJECTED
                    )
                    build.reviewer_feedback = feedback
                    build.reviewed_by = request.user
                    build.reviewed_at = timezone.now()
                    build.save(update_fields=(
                        "status", "reviewer_feedback", "reviewed_by", "reviewed_at",
                    ))
                    if build.submitter_id:
                        notify_user(
                            build.submitter,
                            (
                                f"QA feedback: {build.bug.title}"
                                if build.bug_id else f"QA update: {build.game.title}"
                            ),
                            (
                                f"Your build v{build.version} was "
                                f"{'approved' if decision == QAReview.Decision.PASS else 'rejected'}."
                                + (f" Feedback: {feedback}" if feedback else "")
                            ),
                            bug=build.bug,
                        )
                    if build.fix_submission_id:
                        build.fix_submission.status = (
                            FixSubmission.Status.PASSED if decision == QAReview.Decision.PASS
                            else FixSubmission.Status.FAILED
                        )
                        build.fix_submission.save(update_fields=("status",))
                        bug = build.fix_submission.bug
                        bug.status = (
                            BugReport.Status.VERIFIED if decision == QAReview.Decision.PASS
                            else BugReport.Status.IN_PROGRESS
                        )
                        bug.save(update_fields=("status", "updated_at"))
                        if decision == QAReview.Decision.PASS:
                            BugActivity.objects.create(
                                bug=bug,
                                actor=request.user,
                                message=f"QA {decision.lower()}: {feedback[:180]}",
                            )
                            record_activity(
                                bug.reporter,
                                "bug_verified",
                                f"bug:{bug.pk}:verified",
                            )
                            record_activity(
                                build.submitter,
                                "fix_approved",
                                f"fix:{build.fix_submission.pk}:approved",
                            )
                        if bug.reporter_id:
                            notify_user(
                                bug.reporter,
                                f"QA update: {bug.title}",
                                f"The submitted fix was {'passed' if decision == QAReview.Decision.PASS else 'failed'} by QA.",
                                bug=bug,
                            )
                messages.success(request, f"QA decision recorded: {decision}.")
                record_audit(
                    request.user, f"qa_{decision.lower()}", "build", build.pk,
                    f"Build {build.version} for {build.game.title}",
                )
                return redirect("playtrace_admin:build_detail", build_id=build.pk)
    return render(request, "admin/build_detail.html", {"build": build, "form": form})


@admin_required
def release_list(request):
    releases = Release.objects.select_related("game", "created_by", "published_by").prefetch_related("builds")
    page = Paginator(releases, 20).get_page(request.GET.get("page"))
    return render(request, "admin/release_list.html", {"releases": page})


@admin_required
def release_create(request):
    form = ReleaseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        release = form.save(commit=False)
        release.created_by = request.user
        release.save()
        record_audit(
            request.user, "release_create", "release", release.pk,
            f"{release.game.title} v{release.version}",
        )
        messages.success(request, "Draft release created. Add approved builds and patch notes before publishing.")
        return redirect("playtrace_admin:release_edit", release_id=release.pk)
    return render(request, "admin/release_form.html", {"form": form})


@admin_required
def release_edit(request, release_id):
    release = get_object_or_404(Release.objects.prefetch_related("builds", "patch_notes"), pk=release_id)
    if release.status == Release.Status.PUBLISHED:
        messages.info(request, "Published releases are immutable.")
        return redirect("playtrace_admin:release_list")
    approved_builds = Build.objects.filter(
        status=Build.Status.APPROVED, game=release.game,
    ).select_related("fix_submission")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_build":
            build = get_object_or_404(approved_builds, pk=request.POST.get("build_id"))
            release.builds.add(build)
            record_audit(
                request.user, "release_add_build", "release", release.pk,
                f"Build {build.pk} v{build.version}",
            )
            messages.success(request, "QA-approved build added.")
        elif action == "add_note":
            form = PatchNoteForm(request.POST)
            if form.is_valid():
                note = form.save(commit=False)
                note.release = release
                note.save()
                record_audit(
                    request.user, "patch_note_create", "patch_note", note.pk,
                    f"Release {release.pk}: {note.title}",
                )
                messages.success(request, "Patch note added.")
            else:
                return render(request, "admin/release_edit.html", {
                    "release": release, "builds": approved_builds, "note_form": form,
                })
        elif action == "publish":
            try:
                release.publish(request.user)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                record_audit(
                    request.user, "release_publish", "release", release.pk,
                    f"{release.game.title} v{release.version}",
                )
                messages.success(request, "Release and patch notes published; owners were notified.")
                return redirect("playtrace_admin:release_list")
        return redirect("playtrace_admin:release_edit", release_id=release.pk)
    return render(request, "admin/release_edit.html", {
        "release": release,
        "builds": approved_builds.exclude(releases=release),
        "note_form": PatchNoteForm(),
    })


def protected_upload(request, kind, object_id):
    import mimetypes
    from django.http import Http404
    from admin.models import BugReport

    if kind == "cover":
        game = get_object_or_404(Game, pk=object_id, is_published=True)
        upload = game.cover
        attachment = False
    elif kind in {"evidence", "video"}:
        if not request.user.is_authenticated:
            raise Http404
        bug = get_object_or_404(BugReport, pk=object_id)
        allowed = (
            request.user.role == User.Role.ADMIN
            or bug.reporter_id == request.user.pk
            or bug.developer_id == request.user.pk
        )
        if not allowed:
            raise Http404
        upload = bug.evidence if kind == "evidence" else bug.video
        attachment = False
    elif kind == "build":
        if not request.user.is_authenticated:
            raise Http404
        build = get_object_or_404(Build.objects.select_related("fix_submission__bug"), pk=object_id)
        allowed = (
            request.user.role == User.Role.ADMIN
            or build.submitter_id == request.user.pk
            or (
                build.fix_submission_id
                and build.fix_submission.bug.developer_id == request.user.pk
            )
        )
        if not allowed:
            raise Http404
        upload = build.artifact
        attachment = True
    else:
        raise Http404
    if not upload:
        raise Http404
    content_type, _ = mimetypes.guess_type(upload.name)
    return FileResponse(
        upload.open("rb"),
        as_attachment=attachment,
        content_type=content_type or "application/octet-stream",
    )


@admin_required
def screenshot_upload(request, game_id):
    game = get_object_or_404(Game, pk=game_id)
    form = ScreenshotForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        screenshot = GameScreenshot(
            game=game,
            image=form.cleaned_data["image"],
            caption=form.cleaned_data.get("caption", ""),
        )
        screenshot.save()
        record_audit(
            request.user, "screenshot_upload", "game_screenshot", screenshot.pk,
            f"Game {game.pk}: {screenshot.caption}",
        )
        messages.success(request, "Screenshot uploaded.")
        return redirect("playtrace_admin:game_detail", game_id=game.pk)
    return render(request, "admin/screenshot_form.html", {"form": form, "game": game})


@admin_required
@require_POST
def screenshot_delete(request, screenshot_id):
    shot = get_object_or_404(GameScreenshot, pk=screenshot_id)
    shot_id, game_id, caption = shot.pk, shot.game_id, shot.caption
    shot.image.delete(save=False)
    shot.delete()
    record_audit(
        request.user, "screenshot_delete", "game_screenshot", shot_id,
        f"Game {game_id}: {caption}",
    )
    messages.success(request, "Screenshot deleted.")
    return redirect("playtrace_admin:game_detail", game_id=game_id)


@admin_required
def audit_log(request):
    logs = AuditLog.objects.select_related("actor").order_by("-created_at")
    search = request.GET.get("q", "").strip()
    if search:
        logs = logs.filter(
            Q(action__icontains=search) | Q(details__icontains=search)
            | Q(actor__username__icontains=search)
        )
    action_filter = request.GET.get("action", "").strip()
    if action_filter:
        logs = logs.filter(action=action_filter)
    page = Paginator(logs, 30).get_page(request.GET.get("page"))
    actions = AuditLog.objects.values_list("action", flat=True).distinct().order_by("action")
    return render(request, "admin/audit_log.html", {
        "logs": page,
        "search": search,
        "action_filter": action_filter,
        "actions": actions,
    })


@admin_required
@require_POST
def bug_comment(request, bug_id):
    """Admin can post comments on any bug report."""
    bug = get_object_or_404(BugReport, pk=bug_id)
    form = CommentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            comment = form.save(commit=False)
            comment.bug = bug
            comment.author = request.user
            comment.save()
            BugActivity.objects.create(
                bug=bug, actor=request.user,
                message=f"Admin {request.user.username} added a comment.",
            )
            record_audit(request.user, "bug_comment", "bug", bug.pk, "Admin added a comment.")
            notify_bug_comment(bug, request.user)
        messages.success(request, "Comment added.")
    elif request.method == "POST":
        messages.error(request, "Enter a comment of 2000 characters or fewer.")
    return redirect("playtrace_admin:bug_detail", bug_id=bug.pk)


@admin_required
def creator_channels(request):
    from streams.models import CreatorChannel
    from django.db.models import Count
    channels = CreatorChannel.objects.select_related("user").annotate(
        stream_count=Count("sessions")
    ).order_by("name")
    return render(request, "admin/creator_channels.html", {"channels": channels})


@admin_required
@require_POST
def creator_channel_status(request, channel_id):
    from streams.models import CreatorChannel, LiveSession
    channel = get_object_or_404(CreatorChannel, pk=channel_id)
    action = request.POST.get("action")
    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "A reason is required.")
        return redirect("playtrace_admin:creator_channels")
    if action == "suspend":
        cleanup_failed = False
        sessions = LiveSession.objects.filter(
            channel=channel,
            status__in=(
                LiveSession.Status.STARTING,
                LiveSession.Status.LIVE,
                LiveSession.Status.ENDED,
            ),
        )
        for session in sessions:
            if session.provider == LiveSession.Provider.NATIVE:
                try:
                    remove_native_stream(session)
                except NativeStreamingServiceError:
                    cleanup_failed = True
                else:
                    session.native_path = None
                    session.native_publish_token = ""
                    session.native_playback_url = ""
                    session.native_hls_url = ""
                if cleanup_failed:
                    session.native_publish_token = ""
                    session.native_playback_url = ""
                    session.native_hls_url = ""
            for source in session.co_stream_invitations.select_related("source"):
                source_record = getattr(source, "source", None)
                if not source_record or not source_record.path:
                    continue
                try:
                    remove_native_path(source_record.path)
                except NativeStreamingServiceError:
                    cleanup_failed = True
                else:
                    source_record.status = "REVOKED"
                    source_record.publish_token = ""
                    source_record.save(update_fields=("status", "publish_token"))
            session.status = LiveSession.Status.ENDED
            session.ended_at = timezone.now()
            session.save(update_fields=("status", "ended_at", "native_path", "native_publish_token", "native_playback_url", "native_hls_url"))
        channel.is_active = False
        channel.is_live = False
        channel.save()
        record_audit(request.user, "creator_channel_suspended", "creator_channel", channel.pk, reason)
        if cleanup_failed:
            messages.error(request, f"Channel '{channel.name}' was suspended, but native resources could not be stopped.")
        else:
            messages.success(request, f"Channel '{channel.name}' suspended.")
    elif action == "reactivate":
        live_native_sessions = LiveSession.objects.filter(
            channel=channel,
            provider=LiveSession.Provider.NATIVE,
            native_path__isnull=False,
            native_playback_url__isnull=False,
        ).exclude(native_playback_url="")
        pending_source_cleanup = any(
            invitation.source.status == "PROVISIONED"
            for session in LiveSession.objects.filter(channel=channel)
            for invitation in session.co_stream_invitations.select_related("source")
            if hasattr(invitation, "source")
        )
        if live_native_sessions.exists() or pending_source_cleanup:
            messages.error(request, "Channel cannot be reactivated until native cleanup succeeds.")
            return redirect("playtrace_admin:creator_channels")
        channel.is_active = True
        channel.save()
        record_audit(request.user, "creator_channel_reactivated", "creator_channel", channel.pk, reason)
        messages.success(request, f"Channel '{channel.name}' reactivated.")
    else:
        messages.error(request, "Unknown action.")
    return redirect("playtrace_admin:creator_channels")


@admin_required
def community_moderation(request):
    from community.models import ModerationReport
    status_filter = request.GET.get("status", "").strip()
    reports = ModerationReport.objects.select_related(
        "server", "reporter", "message", "message__author", "message__channel"
    ).order_by("status", "-created_at")
    if status_filter:
        reports = reports.filter(status=status_filter)
    page = Paginator(reports, 25).get_page(request.GET.get("page"))
    return render(request, "admin/community_moderation_queue.html", {
        "reports": page,
        "statuses": ModerationReport.Status.choices,
        "status_filter": status_filter,
    })


@admin_required
@require_POST
def community_moderation_review(request, report_id):
    from community.models import ModerationReport
    report = get_object_or_404(ModerationReport, pk=report_id)
    new_status = request.POST.get("status", "").strip()
    reviewer_note = request.POST.get("reviewer_note", "").strip()
    valid_statuses = [s for s, _ in ModerationReport.Status.choices]
    if new_status not in valid_statuses:
        messages.error(request, "Invalid status.")
        return redirect("playtrace_admin:community_moderation")
    report.status = new_status
    report.reviewer_note = reviewer_note
    report.reviewed_by = request.user
    report.save()
    record_audit(request.user, "community_report_review", "moderation_report", report.pk,
                 f"Status set to {new_status}.")
    messages.success(request, "Report updated.")
    return redirect("playtrace_admin:community_moderation")