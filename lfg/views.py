from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from admin.notifications import notify_user
from lfg.forms import LFGListingForm, LFGReportForm, LFGRequestForm
from lfg.models import LFGListing, LFGReport, LFGRequest


def lfg_discover(request):
    listings = LFGListing.objects.filter(
        is_open=True,
        expires_at__gt=timezone.now(),
    ).select_related("creator", "game")
    search = request.GET.get("q", "").strip()
    if search:
        listings = listings.filter(
            Q(title__icontains=search)
            | Q(game__title__icontains=search)
            | Q(preferred_role__icontains=search)
        )
    region = request.GET.get("region", "").strip()
    if region:
        listings = listings.filter(region__icontains=region)
    game_id = request.GET.get("game", "").strip()
    if game_id.isdigit():
        listings = listings.filter(game_id=int(game_id))
    language = request.GET.get("language", "").strip()
    if language:
        listings = listings.filter(language__icontains=language)
    role = request.GET.get("role", "").strip()
    if role:
        listings = listings.filter(preferred_role__icontains=role)
    skill_level = request.GET.get("skill_level", "").strip()
    if skill_level in LFGListing.SkillLevel.values:
        listings = listings.filter(skill_level=skill_level)
    page = Paginator(listings, 12).get_page(request.GET.get("page"))
    from admin.models import Game
    games = Game.objects.published().order_by("title")
    return render(request, "lfg/discover.html", {
        "listings": page,
        "search": search,
        "region": region,
        "selected_game": game_id,
        "language": language,
        "role": role,
        "selected_skill_level": skill_level,
        "skill_levels": LFGListing.SkillLevel.choices,
        "games": games,
    })


def lfg_detail(request, listing_id):
    listing = get_object_or_404(
        LFGListing.objects.select_related("creator", "game"),
        pk=listing_id,
    )
    player_request = None
    is_participant = False
    if request.user.is_authenticated:
        player_request = listing.requests.filter(user=request.user).first()
        is_participant = bool(
            player_request and player_request.status == LFGRequest.Status.ACCEPTED
        )
    requests = listing.requests.select_related("user") if request.user == listing.creator else []
    participants = listing.requests.filter(
        status=LFGRequest.Status.ACCEPTED,
    ).select_related("user")
    return render(request, "lfg/detail.html", {
        "listing": listing,
        "player_request": player_request,
        "is_participant": is_participant,
        "requests": requests,
        "participants": participants,
        "request_form": LFGRequestForm(),
        "report_form": LFGReportForm(),
        "user_report": (
            listing.reports.filter(reporter=request.user).first()
            if request.user.is_authenticated else None
        ),
    })


@login_required
@require_POST
def report_listing(request, listing_id):
    listing = get_object_or_404(LFGListing, pk=listing_id)
    if listing.creator_id == request.user.pk:
        raise PermissionDenied
    if LFGReport.objects.filter(listing=listing, reporter=request.user).exists():
        messages.info(request, "You have already reported this listing.")
        return redirect("lfg:detail", listing_id=listing.pk)
    form = LFGReportForm(request.POST)
    if form.is_valid():
        report = form.save(commit=False)
        report.listing = listing
        report.reporter = request.user
        report.save()
        messages.success(request, "Your report was sent to the moderation team.")
    else:
        messages.error(request, "Choose a report reason and try again.")
    return redirect("lfg:detail", listing_id=listing.pk)


def _require_report_moderator(user):
    if not user.is_authenticated or not (
        user.is_superuser or user.is_staff or user.role == user.Role.ADMIN
    ):
        raise PermissionDenied


@login_required
def report_queue(request):
    _require_report_moderator(request.user)
    reports = LFGReport.objects.select_related(
        "listing", "listing__creator", "reporter", "reviewer",
    )
    status = request.GET.get("status", LFGReport.Status.PENDING)
    if status in LFGReport.Status.values:
        reports = reports.filter(status=status)
    page = Paginator(reports, 30).get_page(request.GET.get("page"))
    return render(request, "lfg/report_queue.html", {
        "reports": page,
        "selected_status": status,
        "statuses": LFGReport.Status.choices,
    })


@login_required
@require_POST
def review_report(request, report_id):
    _require_report_moderator(request.user)
    status = request.POST.get("status")
    if status not in {LFGReport.Status.ACTION_TAKEN, LFGReport.Status.DISMISSED}:
        raise PermissionDenied
    with transaction.atomic():
        report = get_object_or_404(
            LFGReport.objects.select_for_update(),
            pk=report_id,
            status=LFGReport.Status.PENDING,
        )
        report.status = status
        report.reviewer = request.user
        report.review_note = request.POST.get("review_note", "").strip()[:500]
        report.reviewed_at = timezone.now()
        report.save(update_fields=(
            "status", "reviewer", "review_note", "reviewed_at",
        ))
        if status == LFGReport.Status.ACTION_TAKEN and report.listing.is_open:
            report.listing.is_open = False
            report.listing.save(update_fields=("is_open", "updated_at"))
            notify_user(
                report.listing.creator,
                f"Teammate listing closed: {report.listing.title}",
                "A moderator closed your listing after review.",
            )
    messages.success(request, "Report review recorded.")
    return redirect("lfg:reports")


@login_required
def lfg_create(request):
    form = LFGListingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        listing = form.save(commit=False)
        listing.creator = request.user
        listing.save()
        messages.success(request, "Your teammate listing is live.")
        return redirect("lfg:detail", listing_id=listing.pk)
    return render(request, "lfg/create.html", {"form": form})


@login_required
def lfg_edit(request, listing_id):
    if request.method == "POST":
        with transaction.atomic():
            listing = get_object_or_404(
                LFGListing.objects.select_for_update(),
                pk=listing_id,
                creator=request.user,
            )
            if not listing.is_open or listing.expires_at <= timezone.now():
                messages.error(request, "Closed or expired listings can no longer be edited.")
                return redirect("lfg:detail", listing_id=listing.pk)
            form = LFGListingForm(request.POST, instance=listing)
            if form.is_valid():
                listing = form.save()
                messages.success(request, "Teammate listing updated.")
                return redirect("lfg:detail", listing_id=listing.pk)
    else:
        listing = get_object_or_404(
            LFGListing,
            pk=listing_id,
            creator=request.user,
        )
        if not listing.is_open or listing.expires_at <= timezone.now():
            messages.error(request, "Closed or expired listings can no longer be edited.")
            return redirect("lfg:detail", listing_id=listing.pk)
        form = LFGListingForm(instance=listing)
    return render(request, "lfg/create.html", {
        "form": form,
        "listing": listing,
        "editing": True,
    })


@login_required
@require_POST
def request_to_join(request, listing_id):
    with transaction.atomic():
        listing = get_object_or_404(LFGListing.objects.select_for_update(), pk=listing_id)
        if listing.creator_id == request.user.pk:
            messages.error(request, "You cannot request to join your own listing.")
        elif not listing.is_active:
            messages.error(request, "This teammate listing is closed, expired, or full.")
        else:
            existing = LFGRequest.objects.select_for_update().filter(
                listing=listing,
                user=request.user,
            ).first()
            if existing and existing.status == LFGRequest.Status.ACCEPTED:
                messages.info(request, "You are already in this group.")
            elif existing and existing.status == LFGRequest.Status.PENDING:
                messages.info(request, "Your join request is already pending.")
            elif existing:
                existing.status = LFGRequest.Status.PENDING
                existing.message = request.POST.get("message", "").strip()[:300]
                existing.save(update_fields=("status", "message", "updated_at"))
                notify_user(
                    listing.creator,
                    f"Join request: {listing.title}",
                    f"{request.user.username} requested to join your teammate group.",
                )
                messages.success(request, "Your join request was sent again.")
            else:
                LFGRequest.objects.create(
                    listing=listing,
                    user=request.user,
                    message=request.POST.get("message", "").strip()[:300],
                )
                notify_user(
                    listing.creator,
                    f"Join request: {listing.title}",
                    f"{request.user.username} requested to join your teammate group.",
                )
                messages.success(request, "Your join request was sent.")
    return redirect("lfg:detail", listing_id=listing.pk)


@login_required
@require_POST
def decide_request(request, listing_id, request_id):
    action = request.POST.get("action")
    if action not in {"accept", "decline"}:
        raise PermissionDenied
    with transaction.atomic():
        listing = get_object_or_404(LFGListing.objects.select_for_update(), pk=listing_id)
        if listing.creator_id != request.user.pk:
            raise PermissionDenied
        join_request = get_object_or_404(
            LFGRequest.objects.select_for_update(),
            pk=request_id,
            listing=listing,
            status=LFGRequest.Status.PENDING,
        )
        if action == "accept":
            if not listing.is_active:
                messages.error(request, "This group is closed, expired, or full.")
            else:
                join_request.status = LFGRequest.Status.ACCEPTED
                join_request.save(update_fields=("status", "updated_at"))
                notify_user(
                    join_request.user,
                    f"Request accepted: {listing.title}",
                    f"{listing.creator.username} added you to the teammate group.",
                )
                messages.success(request, "Player added to the group.")
        else:
            join_request.status = LFGRequest.Status.DECLINED
            join_request.save(update_fields=("status", "updated_at"))
            notify_user(
                join_request.user,
                f"Request declined: {listing.title}",
                f"{listing.creator.username} declined your join request.",
            )
            messages.info(request, "Join request declined.")
    return redirect("lfg:detail", listing_id=listing.pk)


@login_required
@require_POST
def leave_group(request, listing_id):
    with transaction.atomic():
        listing = get_object_or_404(LFGListing.objects.select_for_update(), pk=listing_id)
        join_request = get_object_or_404(
            LFGRequest,
            listing=listing,
            user=request.user,
            status=LFGRequest.Status.ACCEPTED,
        )
        join_request.status = LFGRequest.Status.CANCELLED
        join_request.save(update_fields=("status", "updated_at"))
        notify_user(
            listing.creator,
            f"Player left: {listing.title}",
            f"{request.user.username} left the teammate group.",
        )
    messages.info(request, "You left the group.")
    return redirect("lfg:detail", listing_id=listing.pk)


@login_required
@require_POST
def close_listing(request, listing_id):
    listing = get_object_or_404(LFGListing, pk=listing_id, creator=request.user)
    listing.is_open = False
    listing.save(update_fields=("is_open", "updated_at"))
    messages.info(request, "Your teammate listing is closed.")
    return redirect("lfg:detail", listing_id=listing.pk)