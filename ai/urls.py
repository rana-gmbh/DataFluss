from django.urls import path

from . import views, views_assistant as assistant

urlpatterns = [
    path("mcp/", views.mcp_endpoint, name="ai_mcp"),
    path("einstellungen/ki/", views.ai_settings, name="ai_settings"),
    path("einstellungen/ki/schalter/", views.ai_switch, name="ai_switch"),
    path("einstellungen/ki/verbindung/", views.ai_connection, name="ai_connection"),
    path("einstellungen/ki/zugang/", views.ai_token_new, name="ai_token_new"),
    path("einstellungen/ki/zugang/<uuid:pk>/widerrufen/", views.ai_token_revoke, name="ai_token_revoke"),
    path("einstellungen/ki/aenderung/<uuid:pk>/rueckgaengig/", views.ai_change_undo, name="ai_change_undo"),
    path("ki/", assistant.assistant_page, name="ai_assistant"),
    path("ki/senden/", assistant.assistant_send, name="ai_assistant_send"),
    path("ki/anwenden/", assistant.assistant_apply, name="ai_assistant_apply"),
    path("ki/verwerfen/", assistant.assistant_discard, name="ai_assistant_discard"),
    path("ki/neu/", assistant.assistant_new, name="ai_assistant_new"),
]
