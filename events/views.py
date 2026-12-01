from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from admin.notifications import notify_user
from events.forms import GameEventForm, TournamentMatchScheduleForm
from events.models import EventRegistration, GameEvent, TournamentMatch


def _tournament_standings(event):
    rows = {
        registration.user_id: {
            "user": registration.user,
            "wins": 0,
            "losses": 0,
            "matches_played": 0,
        }
        for registration in event.registrations.select_related("user")
    }
    for match in event.matches.exclude(status=TournamentMatch.Status.PENDING):
        player_ids = [match.player_one_id, match.player_two_id]
        for player_id in player_ids:
            if player_id not in rows:
                continue
            if match.status == TournamentMatch.Status.COMPLETED:
                rows[player_id]["matches_played"] += 1
                if match.winner_id == player_id:
                    rows[player_id]["wins"] += 1
                else:
                    rows[player_id]["losses"] += 1
            elif match.status == TournamentMatch.Status.BYE and match.winner_id == player_id:
                rows[player_id]["wins"] += 1
    return sorted(
        rows.values(),
        key=lambda row: (-row["wins"], row["losses"], row["user"].username.lower()),
    )


def event_discover(request):
    events = GameEvent.objects.filter(
        Q(status=GameEvent.Status.LIVE)
        | Q(status=GameEvent.Status.UPCOMING, starts_at__gte=timezone.now())
    ).select_related("organizer", "game")
    search = request.GET.get("q", "").strip()
    if search:
        events = events.filter(title__icontains=search)
    kind = request.GET.get("kind", "").strip()
    if kind in GameEvent.Kind.values:
        events = events.filter(kind=kind)
    page = Paginator(events, 12).get_page(request.GET.get("page"))
    return render(request, "events/discover.html", {
        "events": page,
        "search": search,
        "selected_kind": kind,
        "event_kinds": GameEvent.Kind.choices,
    })


def event_detail(request, slug):
    event = get_object_or_404(
        GameEvent.objects.select_related("organizer", "game"),
        slug=slug,
    )
    is_registered = request.user.is_authenticated and event.registrations.filter(
        user=request.user,
    ).exists()
    tournament_matches = event.matches.select_related(
        "player_one", "player_two", "winner",
    )
    return render(request, "events/detail.html", {
        "event": event,
        "is_registered": is_registered,
        "registrations": event.registrations.select_related("user")[:20],
        "tournament_matches": tournament_matches,
        "tournament_standings": _tournament_standings(event)
        if event.kind == GameEvent.Kind.TOURNAMENT else [],
    })


@login_required
def event_create(request):
    form = GameEventForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        event = form.save(commit=False)
        event.organizer = request.user
        if not event.slug:
            event.slug = slugify(event.title)[:150]
        event.save()
        messages.success(request, "Event created.")
        return redirect("events:detail", slug=event.slug)
    return render(request, "events/create.html", {"form": form})


@login_required
def event_edit(request, slug):
    event = get_object_or_404(GameEvent, slug=slug)
    if event.organizer_id != request.user.pk:
        raise PermissionDenied
    if event.status != GameEvent.Status.UPCOMING or event.matches.exists():
        messages.error(request, "Only upcoming events without a generated bracket can be edited.")
        return redirect("events:detail", slug=event.slug)

    form = GameEventForm(request.POST or None, instance=event)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            event = form.save()
            for registration in event.registrations.select_related("user"):
                notify_user(
                    registration.user,
                    f"Event updated: {event.title}",
                    f"The organizer updated the event schedule or details. It now starts at {event.starts_at:%Y-%m-%d %H:%M %Z}.",
                )
        messages.success(request, "Event updated.")
        return redirect("events:detail", slug=event.slug)
    return render(request, "events/create.html", {
        "form": form,
        "event": event,
        "editing": True,
    })


@login_required
@require_POST
def event_cancel(request, event_id):
    with transaction.atomic():
        event = get_object_or_404(GameEvent.objects.select_for_update(), pk=event_id)
        if event.organizer_id != request.user.pk:
            raise PermissionDenied
        if event.status in (GameEvent.Status.COMPLETED, GameEvent.Status.CANCELLED):
            messages.error(request, "This event can no longer be cancelled.")
        else:
            event.status = GameEvent.Status.CANCELLED
            event.registration_open = False
            event.save(update_fields=("status", "registration_open", "updated_at"))
            for registration in event.registrations.select_related("user"):
                notify_user(
                    registration.user,
                    f"Event cancelled: {event.title}",
                    "The organizer cancelled this event.",
                )
            messages.success(request, "Event cancelled. Existing registrations were preserved.")
    return redirect("events:detail", slug=event.slug)


@login_required
@require_POST
def event_register(request, event_id):
    with transaction.atomic():
        event = get_object_or_404(GameEvent.objects.select_for_update(), pk=event_id)
        if event.organizer_id == request.user.pk:
            messages.info(request, "You are the organizer of this event.")
        elif event.status != GameEvent.Status.UPCOMING or not event.registration_open:
            messages.error(request, "Registration is closed for this event.")
        elif event.starts_at <= timezone.now():
            messages.error(request, "This event has already started.")
        elif EventRegistration.objects.filter(event=event, user=request.user).exists():
            messages.info(request, "You are already registered.")
        elif event.capacity is not None and event.registrations.count() >= event.capacity:
            messages.error(request, "This event has reached capacity.")
        else:
            EventRegistration.objects.create(event=event, user=request.user)
            notify_user(
                event.organizer,
                f"New registration: {event.title}",
                f"{request.user.username} registered for your event.",
            )
            notify_user(
                request.user,
                f"Registration confirmed: {event.title}",
                f"You are registered for the event starting at {event.starts_at:%Y-%m-%d %H:%M %Z}.",
            )
            messages.success(request, "You are registered for the event.")
    return redirect("events:detail", slug=event.slug)


@login_required
@require_POST
def event_unregister(request, event_id):
    event = get_object_or_404(GameEvent, pk=event_id)
    if event.organizer_id == request.user.pk:
        raise PermissionDenied
    if event.matches.exists():
        messages.error(request, "Registrations are locked after the bracket is generated.")
        return redirect("events:detail", slug=event.slug)
    deleted_count, _ = EventRegistration.objects.filter(
        event=event, user=request.user,
    ).delete()
    if deleted_count:
        notify_user(
            event.organizer,
            f"Registration cancelled: {event.title}",
            f"{request.user.username} cancelled their event registration.",
        )
    messages.info(request, "Your event registration was cancelled.")
    return redirect("events:detail", slug=event.slug)


@login_required
@require_POST
def tournament_generate(request, event_id):
    with transaction.atomic():
        event = get_object_or_404(GameEvent.objects.select_for_update(), pk=event_id)
        if event.organizer_id != request.user.pk:
            raise PermissionDenied
        if event.kind != GameEvent.Kind.TOURNAMENT:
            messages.error(request, "Only tournament events have brackets.")
            return redirect("events:detail", slug=event.slug)
        if event.matches.exists():
            messages.error(request, "This tournament bracket has already been generated.")
            return redirect("events:detail", slug=event.slug)

        players = list(
            event.registrations.order_by("created_at", "pk")
            .values_list("user_id", flat=True)
        )
        if len(players) < 2:
            messages.error(request, "At least two registered players are required.")
            return redirect("events:detail", slug=event.slug)

        bracket_size = 1 << (len(players) - 1).bit_length()
        round_count = bracket_size.bit_length() - 1
        seed_order = [1, 2]
        while len(seed_order) < bracket_size:
            next_seed = len(seed_order) * 2 + 1
            seed_order = [seed for current in seed_order for seed in (current, next_seed - current)]
        seeded_players = [players[seed - 1] if seed <= len(players) else None for seed in seed_order]

        match_map = {}
        for round_number in range(1, round_count + 1):
            match_count = bracket_size >> round_number
            for match_number in range(1, match_count + 1):
                match_map[(round_number, match_number)] = TournamentMatch.objects.create(
                    event=event,
                    round_number=round_number,
                    match_number=match_number,
                )

        for match_number, offset in enumerate(range(0, bracket_size, 2), start=1):
            match = match_map[(1, match_number)]
            match.player_one_id = seeded_players[offset]
            match.player_two_id = seeded_players[offset + 1]

        for round_number in range(1, round_count + 1):
            round_matches = sorted(
                (match for (match_round, _), match in match_map.items() if match_round == round_number),
                key=lambda match: match.match_number,
            )
            for match in round_matches:
                if (
                    round_number == 1
                    and (match.player_one_id is None) != (match.player_two_id is None)
                ):
                    match.status = TournamentMatch.Status.BYE
                    match.winner_id = match.player_one_id or match.player_two_id
                else:
                    match.status = TournamentMatch.Status.PENDING
                match.save(update_fields=(
                    "player_one", "player_two", "winner", "status", "updated_at",
                ))

                if match.winner_id and round_number < round_count:
                    next_match = match_map[(round_number + 1, (match.match_number + 1) // 2)]
                    if match.match_number % 2:
                        next_match.player_one_id = match.winner_id
                    else:
                        next_match.player_two_id = match.winner_id

        event.registration_open = False
        event.status = GameEvent.Status.LIVE
        event.save(update_fields=("registration_open", "status", "updated_at"))
    messages.success(request, "Tournament bracket generated.")
    return redirect("events:detail", slug=event.slug)


@login_required
@require_POST
def tournament_record_result(request, event_id, match_id):
    with transaction.atomic():
        event = get_object_or_404(GameEvent.objects.select_for_update(), pk=event_id)
        if event.organizer_id != request.user.pk:
            raise PermissionDenied
        match = get_object_or_404(
            TournamentMatch.objects.select_for_update(),
            pk=match_id,
            event=event,
        )
        winner_id = request.POST.get("winner_id", "")
        valid_winner_ids = {
            str(player_id)
            for player_id in (match.player_one_id, match.player_two_id)
            if player_id is not None
        }
        if match.status != TournamentMatch.Status.PENDING:
            messages.error(request, "This match no longer accepts a result.")
        elif winner_id not in valid_winner_ids:
            messages.error(request, "Choose one of the players in this match.")
        else:
            match.winner_id = int(winner_id)
            match.status = TournamentMatch.Status.COMPLETED
            match.save(update_fields=("winner", "status", "updated_at"))
            for player_id in (match.player_one_id, match.player_two_id):
                if player_id:
                    from django.contrib.auth import get_user_model

                    player = get_user_model().objects.get(pk=player_id)
                    notify_user(
                        player,
                        f"Match result: {event.title}",
                        f"Round {match.round_number}, match {match.match_number} has been recorded.",
                    )

            has_later_round = event.matches.filter(
                round_number__gt=match.round_number,
            ).exists()
            if not has_later_round:
                event.status = GameEvent.Status.COMPLETED
                event.registration_open = False
                event.save(update_fields=("status", "registration_open", "updated_at"))
            else:
                next_match = get_object_or_404(
                    TournamentMatch.objects.select_for_update(),
                    event=event,
                    round_number=match.round_number + 1,
                    match_number=(match.match_number + 1) // 2,
                )
                if match.match_number % 2:
                    next_match.player_one_id = match.winner_id
                    update_fields = ("player_one", "updated_at")
                else:
                    next_match.player_two_id = match.winner_id
                    update_fields = ("player_two", "updated_at")
                next_match.save(update_fields=update_fields)
            messages.success(request, "Match result recorded.")
    return redirect("events:detail", slug=event.slug)


@login_required
@require_POST
def tournament_schedule_match(request, event_id, match_id):
    with transaction.atomic():
        event = get_object_or_404(GameEvent.objects.select_for_update(), pk=event_id)
        if event.organizer_id != request.user.pk:
            raise PermissionDenied
        match = get_object_or_404(
            TournamentMatch.objects.select_for_update(),
            pk=match_id,
            event=event,
        )
        form = TournamentMatchScheduleForm(request.POST)
        if event.status != GameEvent.Status.LIVE:
            messages.error(request, "Match scheduling is available after the tournament begins.")
        elif match.status != TournamentMatch.Status.PENDING:
            messages.error(request, "Only pending matches can be scheduled.")
        elif not match.player_one_id or not match.player_two_id:
            messages.error(request, "Both players must be determined before scheduling this match.")
        elif form.is_valid():
            match.scheduled_at = form.cleaned_data["scheduled_at"]
            match.save(update_fields=("scheduled_at", "updated_at"))
            for player_id in (match.player_one_id, match.player_two_id):
                if player_id:
                    from django.contrib.auth import get_user_model

                    player = get_user_model().objects.get(pk=player_id)
                    notify_user(
                        player,
                        f"Match scheduled: {event.title}",
                        f"Your match is scheduled for {match.scheduled_at:%Y-%m-%d %H:%M %Z}.",
                    )
            messages.success(request, "Match time saved.")
        else:
            messages.error(request, "; ".join(form.errors.get("scheduled_at", [])))
    return redirect("events:detail", slug=event.slug)