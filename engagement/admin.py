from django.contrib import admin

from engagement.models import (
    AIRequestLog,
    Achievement,
    CompatibilityReport,
    GameIncident,
    PlaytestApplication,
    PlaytestCampaign,
    Quest,
    RoadmapItem,
    UserAchievement,
    XPEvent,
)

admin.site.register(
    (AIRequestLog, Achievement, CompatibilityReport, GameIncident, PlaytestApplication,
     PlaytestCampaign, Quest, RoadmapItem, UserAchievement, XPEvent)
)
