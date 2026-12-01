from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from parties.forms import PartyInviteForm, PartyRoomForm, WatchTogetherForm
from parties.models import PartyInvitation, PartyRoom, WatchTogetherSession
from shorts.models import Short
from social.models import Block, Conversation, ConversationMember, Friendship


def party_discover(request):
    rooms = PartyRoom.objects.filter(
        visibility=PartyRoom.Visibility.PUBLIC,
        is_open=True,
    ).select_related("host", "conversation")
    search = request.GET.get("q", "").strip()
    if search:
        rooms = rooms.filter(Q(name__icontains=search) | Q(description__icontains=search))
    page = Paginator(rooms, 12).get_page(request.GET.get("page"))
    return render(request, "parties/discover.html", {"rooms": page, "search": search})


@login_required
def party_create(request):
    form = PartyRoomForm(request.POST or None, host=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            conversation = Conversation.objects.create(
                kind=Conversation.Kind.GROUP,
                name=form.cleaned_data["name"],
                created_by=request.user,
            )
            ConversationMember.objects.create(
                conversation=conversation,
                user=request.user,
                is_admin=True,
            )
            room = PartyRoom.objects.create(
                name=form.cleaned_data["name"],
                description=form.cleaned_data["description"],
                host=request.user,
                conversation=conversation,
                visibility=form.cleaned_data["visibility"],
                max_members=form.cleaned_data["max_members"],
            )
            PartyInvitation.objects.bulk_create([
                PartyInvitation(room=room, inviter=request.user, invitee=invitee)
                for invitee in form.cleaned_data["invitees"]
            ])
        messages.success(request, "Party room created.")
        return redirect("parties:detail", room_id=room.pk)
    return render(request, "parties/create.html", {"form": form})


def party_detail(request, room_id):
    room = get_object_or_404(
        PartyRoom.objects.select_related("host", "conversation"),
        pk=room_id,
    )
    is_member = False
    invitation = None
    if request.user.is_authenticated:
        is_member = ConversationMember.objects.filter(
            conversation=room.conversation,
            user=request.user,
        ).exists()
        invitation = room.invitations.filter(invitee=request.user).first()
    invitation_allows_access = bool(
        invitation
        and invitation.status in (
            PartyInvitation.Status.PENDING,
            PartyInvitation.Status.ACCEPTED,
        )
    )
    if (
        room.visibility == PartyRoom.Visibility.PRIVATE
        and request.user != room.host
        and not is_member
        and not invitation_allows_access
    ):
        raise Http404
    members = room.conversation.memberships.select_related("user")
    invitations = room.invitations.select_related("invitee") if request.user == room.host else []
    invite_form = PartyInviteForm(host=request.user) if request.user == room.host else None
    watch_session = WatchTogetherSession.objects.filter(
        room=room,
        short__is_published=True,
        short__moderation_status=Short.ModerationStatus.CLEAR,
        short__creator__is_active=True,
    ).filter(
        Q(short__creator__creator_channel__isnull=True)
        | Q(
            short__creator__creator_channel__is_active=True,
            short__creator__creator_channel__user__is_active=True,
        ),
    ).select_related("short").first()
    return render(request, "parties/detail.html", {
        "room": room,
        "is_member": is_member,
        "invitation": invitation,
        "members": members,
        "invitations": invitations,
        "invite_form": invite_form,
        "watch_session": watch_session,
        "watch_form": WatchTogetherForm() if request.user == room.host else None,
    })


@login_required
@require_POST
def watch_create(request, room_id):
    room = get_object_or_404(PartyRoom, pk=room_id, host=request.user)
    form = WatchTogetherForm(request.POST)
    if not room.is_open:
        messages.error(request, "This party is closed.")
    elif form.is_valid():
        session, _ = WatchTogetherSession.objects.update_or_create(
            room=room,
            defaults={
                "short": form.cleaned_data["short"],
                "position_seconds": 0,
                "is_playing": False,
                "updated_by": request.user,
            },
        )
        messages.success(request, "Watch Together session is ready.")
        return redirect("parties:watch", session_id=session.pk)
    else:
        messages.error(request, "Choose a published Short to watch together.")
    return redirect("parties:detail", room_id=room.pk)


@login_required
def watch_session(request, session_id):
    session = get_object_or_404(
        WatchTogetherSession.objects.filter(
            short__is_published=True,
            short__moderation_status=Short.ModerationStatus.CLEAR,
            short__creator__is_active=True,
        ).filter(
            Q(short__creator__creator_channel__isnull=True)
            | Q(
                short__creator__creator_channel__is_active=True,
                short__creator__creator_channel__user__is_active=True,
            ),
        ).select_related("room__host", "short__creator"),
        pk=session_id,
    )
    if not ConversationMember.objects.filter(
        conversation=session.room.conversation,
        user=request.user,
    ).exists():
        raise Http404
    return render(request, "parties/watch.html", {
        "session": session,
        "is_host": session.room.host_id == request.user.pk,
    })


def _participants_blocked(room, user):
    participant_ids = room.conversation.memberships.exclude(user=user).values_list(
        "user_id", flat=True,
    )
    return Block.objects.filter(
        Q(blocker=user, blocked_id__in=participant_ids)
        | Q(blocker_id__in=participant_ids, blocked=user)
    ).exists()


@login_required
@require_POST
def party_join(request, room_id):
    with transaction.atomic():
        room = get_object_or_404(PartyRoom.objects.select_for_update(), pk=room_id)
        if not room.is_open:
            messages.error(request, "This party is closed.")
        elif room.visibility != PartyRoom.Visibility.PUBLIC:
            messages.error(request, "Private parties require an invitation.")
        elif ConversationMember.objects.filter(conversation=room.conversation, user=request.user).exists():
            messages.info(request, "You are already in this party.")
        elif room.member_count >= room.max_members:
            messages.error(request, "This party is full.")
        elif _participants_blocked(room, request.user):
            raise PermissionDenied
        else:
            ConversationMember.objects.create(conversation=room.conversation, user=request.user)
            messages.success(request, "You joined the party.")
    return redirect("parties:detail", room_id=room.pk)


@login_required
@require_POST
def party_invite(request, room_id):
    room = get_object_or_404(PartyRoom, pk=room_id, host=request.user)
    form = PartyInviteForm(request.POST, host=request.user)
    if not form.is_valid():
        messages.error(request, "Choose one of your friends to invite.")
        return redirect("parties:detail", room_id=room.pk)
    invitee = form.cleaned_data["invitee"]
    if not room.is_open:
        messages.error(request, "This party is closed.")
    elif room.is_full:
        messages.error(request, "This party is full.")
    elif _participants_blocked(room, invitee):
        raise PermissionDenied
    else:
        invitation, created = PartyInvitation.objects.get_or_create(
            room=room,
            invitee=invitee,
            defaults={"inviter": request.user},
        )
        if not created and invitation.status in (
            PartyInvitation.Status.DECLINED,
            PartyInvitation.Status.REVOKED,
        ):
            invitation.status = PartyInvitation.Status.PENDING
            invitation.inviter = request.user
            invitation.save(update_fields=("status", "inviter", "updated_at"))
        messages.success(request, f"Invitation sent to {invitee.username}.")
    return redirect("parties:detail", room_id=room.pk)


@login_required
@require_POST
def party_respond_invitation(request, invitation_id):
    action = request.POST.get("action")
    if action not in {"accept", "decline"}:
        raise PermissionDenied
    with transaction.atomic():
        invitation = get_object_or_404(
            PartyInvitation.objects.select_for_update().select_related("room__conversation"),
            pk=invitation_id,
            invitee=request.user,
            status=PartyInvitation.Status.PENDING,
        )
        room = PartyRoom.objects.select_for_update().get(pk=invitation.room_id)
        if action == "decline":
            invitation.status = PartyInvitation.Status.DECLINED
            invitation.save(update_fields=("status", "updated_at"))
            messages.info(request, "Party invitation declined.")
        elif not room.is_open:
            messages.error(request, "This party is closed.")
        elif room.member_count >= room.max_members:
            messages.error(request, "This party is full.")
        elif _participants_blocked(room, request.user):
            raise PermissionDenied
        else:
            ConversationMember.objects.get_or_create(
                conversation=room.conversation,
                user=request.user,
            )
            invitation.status = PartyInvitation.Status.ACCEPTED
            invitation.save(update_fields=("status", "updated_at"))
            messages.success(request, "You joined the party.")
    return redirect("parties:detail", room_id=invitation.room_id)


@login_required
@require_POST
def party_leave(request, room_id):
    room = get_object_or_404(PartyRoom, pk=room_id)
    if room.host_id == request.user.pk:
        raise PermissionDenied
    deleted, _ = ConversationMember.objects.filter(
        conversation=room.conversation,
        user=request.user,
    ).delete()
    if deleted:
        PartyInvitation.objects.filter(room=room, invitee=request.user).update(
            status=PartyInvitation.Status.DECLINED,
        )
        messages.info(request, "You left the party.")
    return redirect("parties:discover")


@login_required
@require_POST
def party_close(request, room_id):
    room = get_object_or_404(PartyRoom, pk=room_id, host=request.user)
    room.is_open = False
    room.save(update_fields=("is_open", "updated_at"))
    messages.info(request, "Party room closed.")
    return redirect("parties:detail", room_id=room.pk)