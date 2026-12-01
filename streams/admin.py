from django.contrib import admin

from streams.models import (
    CoStreamInvitation,
    CreatorChannel,
    LiveSession,
    StreamChatMessage,
    StreamReaction,
    StreamViewer,
)

admin.site.register((
    CoStreamInvitation,
    LiveSession,
    StreamChatMessage,
    StreamReaction,
    StreamViewer,
))

@admin.register(CreatorChannel)
class CreatorChannelAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "is_active", "is_live", "is_verified")
    list_filter = ("is_active", "is_verified", "is_live")
    search_fields = ("name", "user__username")
    filter_horizontal = ("collaborators",)
