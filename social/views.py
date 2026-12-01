from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from social.models import (
    ActivityFeedItem,
    Block,
    Conversation,
    ConversationMember,
    DirectMessage,
    Follow,
    FriendRequest,
    Friendship,
    UserProfile,
)
from user.models import User


# ─── helpers ─────────────────────────────────────────────────────────────────

def _mark_online(user):
    try:
        profile = user.profile
        if profile.presence not in (UserProfile.Presence.OFFLINE, UserProfile.Presence.INVISIBLE):
            profile.last_seen = timezone.now()
            profile.save(update_fields=("last_seen",))
    except UserProfile.DoesNotExist:
        pass


def are_friends(user_a, user_b):
    if user_a.pk == user_b.pk:
        return False
    pk_a, pk_b = sorted([user_a.pk, user_b.pk])
    return Friendship.objects.filter(user_a_id=pk_a, user_b_id=pk_b).exists()


def is_blocked(viewer, target):
    return Block.objects.filter(
        Q(blocker=viewer, blocked=target) | Q(blocker=target, blocked=viewer)
    ).exists()


def get_or_create_dm(user_a, user_b):
    """Return or create a 1:1 conversation between two users."""
    # Look for existing direct conversation both are members of
    shared = (
        Conversation.objects
        .filter(kind=Conversation.Kind.DIRECT, memberships__user=user_a)
        .filter(memberships__user=user_b)
        .distinct()
        .first()
    )
    if shared:
        return shared, False
    with transaction.atomic():
        conv = Conversation.objects.create(kind=Conversation.Kind.DIRECT, created_by=user_a)
        ConversationMember.objects.create(conversation=conv, user=user_a)
        ConversationMember.objects.create(conversation=conv, user=user_b)
    return conv, True


# ─── Public profile ───────────────────────────────────────────────────────────

def public_profile(request, username):
    target = get_object_or_404(User, username=username)
    profile, _ = UserProfile.objects.get_or_create(user=target)

    viewer_is_friend = False
    pending_sent = False
    pending_received = False
    is_following = False
    blocked = False

    if request.user.is_authenticated and request.user != target:
        blocked = is_blocked(request.user, target)
        if not blocked:
            viewer_is_friend = are_friends(request.user, target)
            pending_sent = FriendRequest.objects.filter(
                sender=request.user, receiver=target, status=FriendRequest.Status.PENDING,
            ).exists()
            pending_received = FriendRequest.objects.filter(
                sender=target, receiver=request.user, status=FriendRequest.Status.PENDING,
            ).exists()
            is_following = Follow.objects.filter(
                follower=request.user, followee=target,
            ).exists()

    is_owner = request.user.is_authenticated and request.user.pk == target.pk
    if not is_owner:
        if profile.profile_visibility == UserProfile.Visibility.PRIVATE:
            raise Http404
        if (
            profile.profile_visibility == UserProfile.Visibility.FRIENDS
            and not viewer_is_friend
        ):
            raise Http404

    # Respect visibility
    show_activity = is_owner or (
        not blocked
        and (
            profile.activity_visibility == UserProfile.Visibility.PUBLIC
            or (
                profile.activity_visibility == UserProfile.Visibility.FRIENDS
                and viewer_is_friend
            )
        )
    )
    activity = []
    if show_activity:
        activity = ActivityFeedItem.objects.filter(actor=target)[:10]

    # Creator channel
    creator_channel = None
    try:
        creator_channel = target.creator_channel
    except Exception:
        pass

    follower_count = Follow.objects.filter(followee=target).count()
    following_count = Follow.objects.filter(follower=target).count()
    friend_count = (
        Friendship.objects.filter(Q(user_a=target) | Q(user_b=target)).count()
    )

    return render(request, "social/profile.html", {
        "target": target,
        "profile": profile,
        "viewer_is_friend": viewer_is_friend,
        "pending_sent": pending_sent,
        "pending_received": pending_received,
        "is_following": is_following,
        "blocked": blocked,
        "activity": activity,
        "creator_channel": creator_channel,
        "follower_count": follower_count,
        "following_count": following_count,
        "friend_count": friend_count,
        "show_activity": show_activity,
        "show_presence": is_owner or not blocked,
        "show_profile_details": is_owner or not blocked,
    })


@login_required
def edit_profile(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    from social.forms import ProfileEditForm
    form = ProfileEditForm(
        request.POST or None,
        request.FILES or None,
        instance=profile,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile updated.")
        return redirect("social:profile", username=request.user.username)
    return render(request, "social/edit_profile.html", {"form": form, "profile": profile})


# ─── Friends ─────────────────────────────────────────────────────────────────

@login_required
def friends_list(request):
    friends_qs = Friendship.objects.filter(
        Q(user_a=request.user) | Q(user_b=request.user)
    ).select_related("user_a__profile", "user_b__profile")
    pending_in = FriendRequest.objects.filter(
        receiver=request.user, status=FriendRequest.Status.PENDING,
    ).select_related("sender__profile")
    pending_out = FriendRequest.objects.filter(
        sender=request.user, status=FriendRequest.Status.PENDING,
    ).select_related("receiver__profile")
    return render(request, "social/friends.html", {
        "friendships": friends_qs,
        "pending_in": pending_in,
        "pending_out": pending_out,
        "me": request.user,
    })


@login_required
@require_POST
def send_friend_request(request, username):
    target = get_object_or_404(User, username=username)
    if target == request.user:
        messages.error(request, "You cannot send a friend request to yourself.")
        return redirect("social:profile", username=username)
    if is_blocked(request.user, target):
        raise PermissionDenied
    if are_friends(request.user, target):
        messages.info(request, "You are already friends.")
        return redirect("social:profile", username=username)
    obj, created = FriendRequest.objects.get_or_create(
        sender=request.user, receiver=target,
        defaults={"status": FriendRequest.Status.PENDING},
    )
    if not created and obj.status == FriendRequest.Status.DECLINED:
        obj.status = FriendRequest.Status.PENDING
        obj.save(update_fields=("status", "updated_at"))
        created = True
    if created:
        messages.success(request, f"Friend request sent to {target.username}.")
    else:
        messages.info(request, "Friend request already pending.")
    return redirect("social:profile", username=username)


@login_required
@require_POST
def respond_friend_request(request, request_id):
    freq = get_object_or_404(
        FriendRequest, pk=request_id, receiver=request.user, status=FriendRequest.Status.PENDING,
    )
    action = request.POST.get("action")
    if action == "accept":
        with transaction.atomic():
            freq.status = FriendRequest.Status.ACCEPTED
            freq.save(update_fields=("status", "updated_at"))
            pk_a, pk_b = sorted([freq.sender_id, freq.receiver_id])
            Friendship.objects.get_or_create(user_a_id=pk_a, user_b_id=pk_b)
        messages.success(request, f"You and {freq.sender.username} are now friends.")
    elif action == "decline":
        freq.status = FriendRequest.Status.DECLINED
        freq.save(update_fields=("status", "updated_at"))
        messages.info(request, "Friend request declined.")
    return redirect("social:friends")


@login_required
@require_POST
def remove_friend(request, username):
    target = get_object_or_404(User, username=username)
    pk_a, pk_b = sorted([request.user.pk, target.pk])
    Friendship.objects.filter(user_a_id=pk_a, user_b_id=pk_b).delete()
    messages.info(request, f"{target.username} removed from your friends.")
    return redirect("social:friends")


# ─── Follow ───────────────────────────────────────────────────────────────────

@login_required
@require_POST
def toggle_follow(request, username):
    target = get_object_or_404(User, username=username)
    if target == request.user:
        messages.error(request, "You cannot follow yourself.")
        return redirect("social:profile", username=username)
    if is_blocked(request.user, target):
        raise PermissionDenied
    follow, created = Follow.objects.get_or_create(
        follower=request.user, followee=target,
    )
    if created:
        ActivityFeedItem.objects.create(
            actor=request.user,
            kind=ActivityFeedItem.Kind.FOLLOWED_USER,
            target_type="user",
            target_id=str(target.pk),
            detail=f"Followed {target.username}",
        )
        messages.success(request, f"You are now following {target.username}.")
    else:
        follow.delete()
        messages.info(request, f"Unfollowed {target.username}.")
    return redirect("social:profile", username=username)


@login_required
def following_list(request):
    following = Follow.objects.filter(follower=request.user).select_related("followee__profile")
    followers = Follow.objects.filter(followee=request.user).select_related("follower__profile")
    return render(request, "social/following.html", {
        "following": following,
        "followers": followers,
    })


# ─── Block ────────────────────────────────────────────────────────────────────

@login_required
@require_POST
def toggle_block(request, username):
    target = get_object_or_404(User, username=username)
    if target == request.user:
        messages.error(request, "You cannot block yourself.")
        return redirect("social:profile", username=username)
    block, created = Block.objects.get_or_create(blocker=request.user, blocked=target)
    if created:
        # Remove friendship if it exists
        pk_a, pk_b = sorted([request.user.pk, target.pk])
        Friendship.objects.filter(user_a_id=pk_a, user_b_id=pk_b).delete()
        messages.warning(request, f"{target.username} has been blocked.")
    else:
        block.delete()
        messages.info(request, f"{target.username} has been unblocked.")
    return redirect("social:profile", username=username)


# ─── Direct Messages ─────────────────────────────────────────────────────────

@login_required
def inbox(request):
    query = request.GET.get("q", "").strip()
    memberships = (
        ConversationMember.objects
        .filter(user=request.user)
        .select_related("conversation__created_by")
        .prefetch_related("conversation__memberships__user__profile")
        .order_by("-conversation__updated_at")
    )
    if query:
        memberships = memberships.filter(
            Q(conversation__messages__body__icontains=query)
            | Q(conversation__memberships__user__username__icontains=query)
        ).distinct()
    return render(request, "social/inbox.html", {
        "memberships": memberships,
        "query": query,
    })


@login_required
def conversation(request, conv_id):
    membership = get_object_or_404(
        ConversationMember, conversation_id=conv_id, user=request.user,
    )
    conv = membership.conversation
    if conv.kind == Conversation.Kind.DIRECT:
        other_member_ids = conv.memberships.exclude(user=request.user).values_list(
            "user_id", flat=True,
        )
        if Block.objects.filter(
            Q(blocker=request.user, blocked_id__in=other_member_ids)
            | Q(blocker_id__in=other_member_ids, blocked=request.user)
        ).exists():
            raise PermissionDenied
    search_query = request.GET.get("q", "").strip()
    messages_qs = DirectMessage.objects.filter(
        conversation=conv, is_deleted=False,
    ).select_related("sender__profile")
    if search_query:
        messages_qs = messages_qs.filter(body__icontains=search_query)
    page = Paginator(messages_qs.order_by("created_at"), 40).get_page(
        request.GET.get("page", "last"),
    )

    # Mark as read
    membership.last_read_at = timezone.now()
    membership.save(update_fields=("last_read_at",))

    if request.method == "POST":
        body = request.POST.get("body", "").strip()
        if body:
            msg = DirectMessage.objects.create(
                conversation=conv,
                sender=request.user,
                body=body,
            )
            conv.updated_at = timezone.now()
            conv.save(update_fields=("updated_at",))
            # Real-time broadcast via Channels
            from asgiref.sync import async_to_sync
            from channels.layers import get_channel_layer
            layer = get_channel_layer()
            if layer:
                group = f"conv_{conv.pk}"
                async_to_sync(layer.group_send)(group, {
                    "type": "chat.message",
                    "message_id": msg.pk,
                    "sender": request.user.username,
                    "body": body,
                    "created_at": msg.created_at.isoformat(),
                })
        return redirect("social:conversation", conv_id=conv.pk)

    # Determine the other participant name for display
    other_members = conv.memberships.exclude(user=request.user).select_related("user")
    return render(request, "social/conversation.html", {
        "conv": conv,
        "membership": membership,
        "messages_page": page,
        "other_members": other_members,
        "search_query": search_query,
    })


@login_required
def start_dm(request, username):
    target = get_object_or_404(User, username=username)
    if target == request.user:
        return redirect("social:inbox")
    if is_blocked(request.user, target):
        messages.error(request, "You cannot message this user.")
        return redirect("social:profile", username=username)
    conv, _ = get_or_create_dm(request.user, target)
    return redirect("social:conversation", conv_id=conv.pk)
