"""My bookings URLs."""

from django.urls import path

from apps.customers import views

app_name = "customers"

urlpatterns = [
    path("", views.home, name="home"),
    path("sign-in/", views.sign_in, name="sign_in"),
    path("sign-in/sent/", views.sent, name="sent"),
    path("sign-out/", views.sign_out, name="sign_out"),
    path("link/<str:token>/", views.link, name="link"),
    path("<int:booking_id>/", views.detail, name="detail"),
    path("<int:booking_id>/documents/<str:number>.pdf", views.document, name="document"),
    path("<int:booking_id>/book-again/", views.book_again, name="book_again"),
    path("<int:booking_id>/request/<slug:kind>/", views.make_request, name="request"),
]
