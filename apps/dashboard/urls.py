"""Staff URLs. Mounted under the admin URL, ahead of the admin's own catch-all."""

from django.contrib import admin
from django.urls import path

from apps.dashboard.views import bookings, items, more, schedule, sourcing, today

app_name = "dashboard"

urlpatterns = [
    path("", admin.site.admin_view(today.dashboard), name="home"),
    path("resolve/<int:booking_id>/", today.resolve_attention, name="resolve_attention"),
    path("requests/<int:request_id>/", today.answer_request, name="answer_request"),
    # Bookings
    path("bookings/", bookings.booking_list, name="bookings"),
    path("bookings/<int:booking_id>/", bookings.booking, name="booking"),
    path("bookings/sourcing/", sourcing.sourcing_list, name="sourcing"),
    path("bookings/sourcing/<int:need_id>/", sourcing.sourcing_update, name="sourcing_update"),
    path(
        "bookings/<int:booking_id>/send-balance/", today.send_balance, name="booking_send_balance"
    ),
    path(
        "bookings/<int:booking_id>/send-invoice/",
        bookings.send_invoice,
        name="booking_send_invoice",
    ),
    path(
        "bookings/<int:booking_id>/resend-reminder/",
        bookings.resend_reminder,
        name="booking_resend_reminder",
    ),
    path("bookings/<int:booking_id>/sync/", bookings.sync_with_stripe, name="booking_sync"),
    # Calendar and crew
    path("calendar/", schedule.calendar_page, name="calendar"),
    path("crew/", schedule.crew_today, name="crew"),
    path("crew/<str:day>/", schedule.crew_day, name="crew_day"),
    path("crew/<str:day>/run-sheet.pdf", schedule.run_sheet, name="run_sheet"),
    path("crew/mark/<int:booking_id>/", schedule.crew_mark, name="crew_mark"),
    # Items
    path("items/", items.item_list, name="items"),
    path("items/categories/", items.category_list, name="categories"),
    path("items/<int:item_id>/", items.item_detail, name="item"),
    path("items/<int:item_id>/active/", items.item_active, name="item_active"),
    path(
        "items/<int:item_id>/photos/<int:photo_id>/<slug:action>/",
        items.item_photo_action,
        name="item_photo_action",
    ),
    path("photos/", items.old_photo_list, name="photo_items"),
    path("photos/<int:item_id>/", items.old_item_photos, name="item_photos"),
    # More
    path("more/", more.more_page, name="more"),
    path("more/switch/", more.switch, name="switch"),
    path("more/site-settings/", more.settings_site, name="settings_site"),
    path("more/payment-plan/", more.settings_payment_plan, name="settings_payment_plan"),
    path("more/delivery-areas/", more.delivery_areas, name="delivery_areas"),
    path("more/promo-codes/", more.promo_codes, name="promo_codes"),
    path("more/packages/", more.packages, name="packages"),
    path("more/home-photos/", more.home_photos, name="home_photos"),
    path("more/about/", more.about_team, name="about_team"),
    path("more/contacts/", more.contacts, name="contacts"),
    path("more/messages/", more.messages_page, name="messages"),
    path("more/people/", more.people, name="people"),
    path("more/money/", more.money, name="money"),
    path("more/help/", more.help_page, name="help"),
]
