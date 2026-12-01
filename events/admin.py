from django.contrib import admin

from events.models import EventRegistration, GameEvent


class EventRegistrationInline(admin.TabularInline):
    model = EventRegistration
    extra = 0
    readonly_fields = ("user", "created_at")
    can_delete = False


@admin.register(GameEvent)
class GameEventAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "status", "organizer", "starts_at")
    list_filter = ("kind", "status", "registration_open")
    search_fields = ("title", "organizer__username")
    prepopulated_fields = {"slug": ("title",)}
    inlines = (EventRegistrationInline,)