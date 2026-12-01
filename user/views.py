import logging
import smtplib
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.views import LoginView
from django.contrib.auth.views import PasswordChangeView
from django.conf import settings
from django.core.mail import send_mail
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.db import transaction
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse, reverse_lazy
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework import serializers, status
from rest_framework.generics import CreateAPIView, ListAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer,
    TokenRefreshSerializer,
)
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.settings import api_settings as jwt_api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from admin.forms import CommentForm
from admin.models import (
    BugActivity,
    BugComment,
    BugReport,
    Game,
    GameOwnership,
    Notification,
    PatchNote,
    WishlistItem,
)
from admin.notifications import notify_admins, notify_bug_comment
from admin.workflow import record_audit
from events.models import GameEvent
from shorts.models import Short
from streams.models import LiveSession
from user.forms import (
    BugReportForm,
    EmailVerificationAuthenticationForm,
    ProfileForm,
    RegisterForm,
)
from user.models import User
from user.permissions import role_required
from user.tokens import email_verification_token


logger = logging.getLogger(__name__)


def _send_email_verification(user, request):
    uid = urlsafe_base64_encode(str(user.pk).encode())
    token = email_verification_token.make_token(user)
    verification_url = request.build_absolute_uri(
        reverse("user:verify_email", args=(uid, token)),
    )
    try:
        sent = send_mail(
            "Verify your PlayTrace email",
            (
                f"Hello {user.username},\n\n"
                f"Verify your email address using this link:\n{verification_url}\n\n"
                "The link expires after the configured password-reset timeout."
            ),
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except (OSError, smtplib.SMTPException):
        logger.exception("Email verification delivery failed for user id %s", user.pk)
        return False
    return sent == 1


class RoleLoginView(LoginView):
    template_name = "user/login.html"
    redirect_authenticated_user = True
    authentication_form = EmailVerificationAuthenticationForm

    def get_form(self, form_class=None):
        from user.forms import apply_bootstrap

        form = super().get_form(form_class)
        apply_bootstrap(form)
        return form

    def get_success_url(self):
        if self.request.user.role == User.Role.ADMIN:
            return reverse_lazy("playtrace_admin:dashboard")
        if self.request.user.role == User.Role.DEVELOPER:
            return reverse_lazy("developer:dashboard")
        if self.request.user.role == User.Role.USER:
            redirect_url = self.get_redirect_url()
            if redirect_url:
                try:
                    match = resolve(urlsplit(redirect_url).path)
                except Resolver404:
                    match = None
                if match and match.namespace == "user" and match.url_name == "game_detail":
                    return redirect_url
        return reverse_lazy("user:dashboard")


class VerifiedTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        if user.email_verified_at is None:
            raise serializers.ValidationError(
                "Verify your email address before requesting an API token.",
            )
        return super().get_token(user)


class VerifiedTokenRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        try:
            refresh = RefreshToken(attrs["refresh"])
        except TokenError as exc:
            raise InvalidToken("Token is invalid or expired") from exc
        user_id = refresh.payload.get(jwt_api_settings.USER_ID_CLAIM)
        if not User.objects.filter(
            **{
                jwt_api_settings.USER_ID_FIELD: user_id,
                "email_verified_at__isnull": False,
                "is_active": True,
            },
        ).exists():
            raise serializers.ValidationError(
                "An active, verified account is required to refresh this token.",
            )
        return super().validate(attrs)


class VerifiedTokenObtainPairView(TokenObtainPairView):
    serializer_class = VerifiedTokenObtainPairSerializer


class VerifiedTokenRefreshView(TokenRefreshView):
    serializer_class = VerifiedTokenRefreshSerializer


class RolePasswordChangeView(PasswordChangeView):
    template_name = "user/password_change.html"
    success_url = reverse_lazy("user:profile")

    def get_form(self, form_class=None):
        from user.forms import apply_bootstrap

        form = super().get_form(form_class)
        apply_bootstrap(form)
        return form


def register(request):
    if request.user.is_authenticated:
        return redirect("user:profile")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        account = form.save()
        if _send_email_verification(account, request):
            messages.success(
                request,
                "Your player account was created. Verify your email before signing in.",
            )
        else:
            messages.error(
                request,
                "Your account was created, but the verification email could not be sent. "
                "Request another email from the sign-in page.",
            )
        return redirect("user:login")
    return render(request, "user/register.html", {"form": form})


def verify_email(request, uidb64, token):
    try:
        user_id = force_str(urlsafe_base64_decode(uidb64))
        account = User.objects.get(pk=user_id)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        raise Http404
    if account.email_verified_at is not None:
        return HttpResponseBadRequest("This verification link has already been used.")
    if not email_verification_token.check_token(account, token):
        return HttpResponseBadRequest("This verification link is invalid or expired.")
    account.email_verified_at = timezone.now()
    account.save(update_fields=("email_verified_at",))
    messages.success(request, "Your email address has been verified.")
    if request.user.is_authenticated and request.user.pk == account.pk:
        return redirect("user:profile")
    return redirect("user:login")


@require_POST
def resend_email_verification(request):
    if request.user.is_authenticated:
        account = request.user
    else:
        email = request.POST.get("email", "").strip()
        account = User.objects.filter(email__iexact=email).first() if email else None
    if account is not None and account.email_verified_at is None:
        _send_email_verification(account, request)
    if request.user.is_authenticated:
        messages.info(
            request,
            "If your account needs verification, a new link has been sent.",
        )
        return redirect("user:profile")
    else:
        messages.success(
            request,
            "If an unverified account matches that email, a new verification link has been sent.",
        )
        return redirect("user:login")


def dashboard(request):
    if not request.user.is_authenticated:
        return redirect("user:login")
    if request.user.role == User.Role.ADMIN:
        return redirect("playtrace_admin:dashboard")
    if request.user.role == User.Role.DEVELOPER:
        return redirect("developer:dashboard")
    return redirect("user:profile")


def discover(request):
    slideshow_games = list(
        Game.objects.published().order_by("-created_at", "title"),
    )
    featured_games = slideshow_games[:4]
    featured = featured_games[0] if featured_games else None
    featured_owned_ids = set()
    featured_full_owned_ids = set()
    if featured and request.user.is_authenticated:
        ownerships = list(GameOwnership.objects.filter(
                user=request.user,
                game__in=featured_games,
            ).values_list("game_id", "is_demo"))
        featured_owned_ids = {game_id for game_id, _ in ownerships}
        featured_full_owned_ids = {
            game_id for game_id, is_demo in ownerships if not is_demo
        }
    featured_owned = featured is not None and featured.pk in featured_owned_ids
    recent_games = Game.objects.published().order_by("-created_at", "title")
    if featured_games:
        recent_games = recent_games.exclude(pk__in=[game.pk for game in featured_games])
    latest_updates = PatchNote.objects.filter(
        is_published=True,
        release__status="PUBLISHED",
        release__game__is_published=True,
        release__game__is_archived=False,
    ).select_related("release__game").order_by("-published_at", "-created_at")[:3]
    live_sessions = LiveSession.objects.filter(
        status=LiveSession.Status.LIVE,
        creator__is_active=True,
    ).filter(
        Q(channel__isnull=True)
        | Q(channel__is_active=True, channel__user__is_active=True)
    ).select_related("creator", "channel", "game").order_by("-started_at", "-created_at")[:3]
    upcoming_events = GameEvent.objects.filter(
        Q(status=GameEvent.Status.LIVE)
        | Q(status=GameEvent.Status.UPCOMING, starts_at__gte=timezone.now()),
    ).select_related("organizer", "game").order_by("starts_at", "title")[:3]
    published_shorts = Short.objects.filter(
        is_published=True,
        processing_status=Short.ProcessingStatus.READY,
        moderation_status=Short.ModerationStatus.CLEAR,
        creator__is_active=True,
    ).filter(
        Q(creator__creator_channel__isnull=True)
        | Q(
            creator__creator_channel__is_active=True,
            creator__creator_channel__user__is_active=True,
        )
    ).select_related("creator", "game").order_by("-created_at")[:4]
    return render(request, "user/discover.html", {
        "featured": featured,
        "featured_games": featured_games,
        "slideshow_games": slideshow_games,
        "featured_owned_ids": featured_owned_ids,
        "featured_full_owned_ids": featured_full_owned_ids,
        "featured_owned": featured_owned,
        "recent_games": recent_games[:3],
        "published_game_count": Game.objects.published().count(),
        "latest_updates": latest_updates,
        "live_sessions": live_sessions,
        "upcoming_events": upcoming_events,
        "published_shorts": published_shorts,
    })


def store(request):
    games = Game.objects.published().order_by("-created_at", "title")
    search = request.GET.get("q", "").strip()
    if search:
        games = games.filter(title__icontains=search) | games.filter(description__icontains=search)
    genre = request.GET.get("genre", "").strip()
    if genre in Game.Genre.values:
        games = games.filter(genre=genre)
    ordering = request.GET.get("sort", "newest")
    ordering_fields = {
        "newest": ("-created_at", "title"),
        "title": ("title",),
        "oldest": ("created_at", "title"),
    }
    if ordering not in ordering_fields:
        ordering = "newest"
    games = games.order_by(*ordering_fields[ordering])
    page = Paginator(games, 9).get_page(request.GET.get("page"))
    owned_ids = set()
    full_owned_ids = set()
    if request.user.is_authenticated and request.user.role == User.Role.USER:
        ownerships = GameOwnership.objects.filter(
            user=request.user,
            game__in=page.object_list,
        )
        owned_ids = set(ownerships.values_list("game_id", flat=True))
        full_owned_ids = set(ownerships.filter(is_demo=False).values_list("game_id", flat=True))
    genres = Game.objects.published().exclude(genre="").order_by().values_list(
        "genre", flat=True,
    ).distinct()
    return render(request, "user/store.html", {
        "games": page,
        "search": search,
        "selected_genre": genre,
        "selected_sort": ordering,
        "genres": [(value, Game.Genre(value).label) for value in genres],
        "owned_ids": owned_ids,
        "full_owned_ids": full_owned_ids,
    })


def game_detail(request, slug):
    game = get_object_or_404(Game.objects.published(), slug=slug)
    ownership = GameOwnership.objects.filter(
        user=request.user, game=game,
    ).first() if request.user.is_authenticated else None
    owned = ownership is not None
    wishlisted = request.user.is_authenticated and WishlistItem.objects.filter(
        user=request.user, game=game,
    ).exists()
    notes = PatchNote.objects.filter(
        release__game=game,
        release__status="PUBLISHED",
        is_published=True,
    ).select_related("release")
    releases = game.releases.filter(status="PUBLISHED").prefetch_related("patch_notes")
    related = Game.objects.published().exclude(pk=game.pk)
    if game.genre:
        related = related.filter(genre=game.genre)
    related = related.order_by("-created_at", "title")[:4]
    return render(request, "user/game_detail.html", {
        "game": game,
        "owned": owned,
        "ownership": ownership,
        "is_full_owner": bool(ownership and not ownership.is_demo),
        "wishlisted": wishlisted,
        "patch_notes": notes,
        "releases": releases,
        "related_games": related,
        "screenshots": game.screenshots.all(),
    })


@role_required(User.Role.USER)
@require_POST
def acquire_game(request, slug):
    game = get_object_or_404(Game.objects.published(), slug=slug)
    if game.sales_enabled and game.price > 0:
        messages.error(request, "This game is sold through secure checkout. Use Buy Now to purchase it.")
        return redirect("user:game_detail", slug=game.slug)
    _, created = GameOwnership.objects.get_or_create(user=request.user, game=game)
    if created:
        record_audit(request.user, "acquire_game", "game", game.pk, game.title)
        messages.success(request, "Demo access added to your library. No payment was processed.")
    else:
        messages.info(request, "This game is already in your library.")
    return redirect("user:library")


@role_required(User.Role.USER)
def library(request):
    games = Game.objects.published().filter(owners__user=request.user).distinct()
    search = request.GET.get("q", "").strip()
    if search:
        games = games.filter(title__icontains=search)
    genre = request.GET.get("genre", "").strip()
    if genre in Game.Genre.values:
        games = games.filter(genre=genre)
    games = games.order_by("-owners__acquired_at")
    ownerships = GameOwnership.objects.filter(
        user=request.user,
        game__in=games,
    ).select_related("game").order_by("-acquired_at")
    return render(request, "user/library.html", {
        "games": games,
        "ownerships": ownerships,
        "search": search,
        "selected_genre": genre,
        "genres": [(value, Game.Genre(value).label) for value in Game.objects.published().filter(
            owners__user=request.user,
        ).exclude(genre="").order_by().values_list("genre", flat=True).distinct()],
    })


@role_required(User.Role.USER)
def report_bug(request, slug=None):
    selected_game = None
    if slug is not None:
        selected_game = get_object_or_404(
            Game.objects.published().filter(owners__user=request.user).distinct(),
            slug=slug,
        )
    form = BugReportForm(
        request.POST or None,
        request.FILES or None,
        user=request.user,
        selected_game=selected_game,
    )
    if request.method == "POST" and form.is_valid():
        bug = form.save(commit=False)
        bug.reporter = request.user
        bug.save()
        BugActivity.objects.create(
            bug=bug,
            actor=request.user,
            message="Bug report submitted.",
        )
        record_audit(request.user, "submit_bug", "bug", bug.pk, bug.reference)
        notify_admins(
            f"New bug report: {bug.title}",
            f"{request.user.username} reported an issue in {bug.game.title}.",
            bug=bug,
        )
        messages.success(request, f"Bug report submitted. Reference {bug.reference}.")
        return redirect("user:my_bugs")
    return render(request, "user/bug_form.html", {
        "form": form,
        "game": selected_game,
        "user_side": True,
    })


@role_required(User.Role.USER)
def my_bugs(request):
    bugs = BugReport.objects.filter(reporter=request.user).select_related("game", "developer")
    search = request.GET.get("q", "").strip()
    if search:
        bugs = bugs.filter(title__icontains=search)
    status = request.GET.get("status", "").strip()
    if status in BugReport.Status.values:
        bugs = bugs.filter(status=status)
    severity = request.GET.get("severity", "").strip()
    if severity in BugReport.Severity.values:
        bugs = bugs.filter(severity=severity)
    game_id = request.GET.get("game", "").strip()
    if game_id.isdigit():
        bugs = bugs.filter(game_id=game_id)
    return render(request, "user/my_bugs.html", {
        "bugs": Paginator(bugs, 12).get_page(request.GET.get("page")),
        "search": search,
        "statuses": BugReport.Status.choices,
        "severities": BugReport.Severity.choices,
        "games": Game.objects.filter(bugs__reporter=request.user).distinct(),
    })


@role_required(User.Role.USER)
def bug_detail(request, bug_id):
    bug = get_object_or_404(
        BugReport.objects.prefetch_related(
            "activities", "comments", "fix_submissions__builds__reviews",
        ),
        pk=bug_id,
        reporter=request.user,
    )
    return render(request, "user/bug_detail.html", {"bug": bug})


@role_required(User.Role.USER)
@require_POST
def bug_comment(request, bug_id):
    bug = get_object_or_404(BugReport, pk=bug_id, reporter=request.user)
    form = CommentForm(request.POST)
    if form.is_valid():
        with transaction.atomic():
            comment = form.save(commit=False)
            comment.bug = bug
            comment.author = request.user
            comment.save()
            BugActivity.objects.create(
                bug=bug,
                actor=request.user,
                message="Reporter added a comment.",
            )
            record_audit(request.user, "bug_comment", "bug", bug.pk, "Reporter added a comment.")
            notify_bug_comment(bug, request.user)
        messages.success(request, "Comment posted.")
    else:
        messages.error(request, "Enter a comment of 2000 characters or fewer.")
    return redirect("user:bug_detail", bug_id=bug.pk)


@login_required
def notifications(request):
    items = Notification.objects.filter(recipient=request.user).select_related("bug", "release")
    return render(request, "user/notifications.html", {"notifications": items})


@login_required
@require_POST
def mark_all_notifications_read(request):
    Notification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    messages.success(request, "All notifications marked as read.")
    return redirect("user:notifications")


@login_required
@require_POST
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(Notification, pk=notification_id, recipient=request.user)
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    return redirect("user:notifications")


def patch_notes(request):
    notes = PatchNote.objects.filter(
        is_published=True,
        release__status="PUBLISHED",
        release__game__is_published=True,
        release__game__is_archived=False,
    ).select_related("release__game")
    return render(request, "user/patch_notes.html", {"patch_notes": notes})


@role_required(User.Role.USER)
def wishlist(request):
    items = WishlistItem.objects.filter(user=request.user).select_related("game")
    return render(request, "user/wishlist.html", {"items": items})


@role_required(User.Role.USER)
@require_POST
def toggle_wishlist(request, slug):
    game = get_object_or_404(Game.objects.published(), slug=slug)
    item, created = WishlistItem.objects.get_or_create(user=request.user, game=game)
    if created:
        messages.success(request, f"{game.title} was added to your wishlist.")
    else:
        item.delete()
        messages.info(request, f"{game.title} was removed from your wishlist.")
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = reverse_lazy("user:game_detail", args=(slug,))
    return redirect(next_url)


@role_required(User.Role.USER)
def access_history(request):
    ownerships = GameOwnership.objects.filter(user=request.user).select_related("game").order_by("-acquired_at")
    return render(request, "user/access_history.html", {"ownerships": ownerships})


@role_required(User.Role.USER, User.Role.ADMIN, User.Role.DEVELOPER)
def profile(request):
    if request.method == "POST":
        return profile_edit(request)

    context = {}
    if request.user.role == User.Role.USER:
        user_bugs = BugReport.objects.filter(reporter=request.user)
        context.update({
            "ownership_count": GameOwnership.objects.filter(user=request.user).count(),
            "bug_count": user_bugs.count(),
            "open_bug_count": user_bugs.exclude(
                status__in=(BugReport.Status.VERIFIED, BugReport.Status.CLOSED),
            ).count(),
            "resolved_bug_count": user_bugs.filter(
                status__in=(BugReport.Status.VERIFIED, BugReport.Status.CLOSED),
            ).count(),
            "unread_count": Notification.objects.filter(
                recipient=request.user, read_at__isnull=True,
            ).count(),
            "wishlist_count": WishlistItem.objects.filter(user=request.user).count(),
            "recent_games": Game.objects.published().filter(
                owners__user=request.user,
            ).order_by("-owners__acquired_at")[:4],
            "recent_bugs": user_bugs.select_related("game").order_by("-updated_at")[:5],
            "latest_patch_notes": PatchNote.objects.filter(
                is_published=True,
                release__status="PUBLISHED",
                release__game__is_published=True,
            ).select_related("release__game")[:3],
        })
    return render(request, "user/profile.html", context)


@role_required(User.Role.USER, User.Role.ADMIN, User.Role.DEVELOPER)
def profile_edit(request):
    previous_email = request.user.email
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        account = form.save(commit=False)
        email_changed = account.email != previous_email
        if email_changed:
            account.email_verified_at = None
        account.save()
        if email_changed and not _send_email_verification(account, request):
            messages.error(
                request,
                "Profile saved, but the new email could not be verified because the "
                "verification email could not be sent.",
            )
        elif email_changed:
            messages.success(
                request,
                "Profile saved. Verify your new email address using the link we sent.",
            )
        else:
            messages.success(request, "Profile saved.")
        return redirect("user:profile")
    return render(request, "user/profile_edit.html", {"form": form})


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ("username", "email", "password")

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
            role=User.Role.USER,
        )


class RegisterAPI(CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = (AllowAny,)

    def create(self, request, *args, **kwargs):
        self.email_sent = False
        response = super().create(request, *args, **kwargs)
        if not self.email_sent:
            return Response(
                {"detail": "Account created, but verification email delivery failed."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return response

    def perform_create(self, serializer):
        account = serializer.save()
        self.email_sent = _send_email_verification(account, self.request)


class PublishedGamesAPI(ListAPIView):
    permission_classes = (AllowAny,)

    def get_queryset(self):
        return Game.objects.published()

    def list(self, request, *args, **kwargs):
        return Response([
            {
                "title": game.title,
                "slug": game.slug,
                "description": game.description,
                "genre": game.genre,
                "version": game.version,
            }
            for game in self.get_queryset()
        ])


class MyBugsAPI(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != User.Role.USER:
            return HttpResponseForbidden()
        bugs = BugReport.objects.filter(reporter=request.user).select_related("game")
        return Response([
            {
                "id": bug.pk,
                "reference": bug.reference,
                "game": bug.game.title,
                "title": bug.title,
                "severity": bug.severity,
                "status": bug.status,
            }
            for bug in bugs
        ])
