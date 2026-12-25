from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import LogoutView
from django.urls import path
from django.views.generic import RedirectView

from people import account_views as account
from people import staff_views as staff
from people import views as people
from rules import change_views as rules
from rules import views as first_rules
from spending import budget_views, purchase_views, report_views, views

from . import pages

urlpatterns = [
    path("", pages.home, name="requests"),
    path("privacy", pages.privacy, name="privacy"),
    path("to-decide", views.to_decide, name="to-decide"),
    path("rules", views.rules, name="rules"),
    path("rules/start", first_rules.start, name="start-rules"),
    path("rules/preview", first_rules.preview, name="rules-preview"),
    path("rules/change", rules.change, name="change-rules"),
    path("rules/change/preview", rules.preview, name="change-preview"),
    path("rules/versions", rules.versions, name="versions"),
    path("rules/waiting", rules.waiting, name="move-waiting"),
    path("budgets", budget_views.budgets, name="budgets"),
    path(
        "budgets/new/<str:quarter>",
        budget_views.set_many,
        name="set-budgets",
    ),
    path(
        "budgets/<int:key>/<str:quarter>", budget_views.budget, name="budget"
    ),
    path("reports", report_views.reports, name="reports"),
    path("reports/file", report_views.download, name="download"),
    path("away", people.away, name="away"),
    path("away/<int:key>/cancel", people.cancel_deputy, name="cancel-deputy"),
    path("people", people.people, name="people"),
    path("people/<int:key>", people.person, name="person"),
    path("people/<int:key>/details", staff.details, name="details"),
    path(
        "people/<int:key>/administrator",
        staff.administrator,
        name="administrator",
    ),
    path(
        "people/<int:key>/password",
        account.password_link,
        name="password-link",
    ),
    path("reset/<str:who>/<str:token>", account.reset, name="reset"),
    path("forgot", account.forgot, name="forgot"),
    path("confirm/<str:token>", account.confirm_email, name="confirm-email"),
    path("account", account.account, name="account"),
    path("account/confirm", account.send_confirm, name="send-confirm"),
    path("account/emails", account.emails, name="emails"),
    path("company/close", account.close, name="close"),
    path("company/keep", account.keep, name="keep"),
    path("departments/new", staff.department, name="new-department"),
    path("departments/<int:key>", staff.department, name="department"),
    path("invitations/new", staff.invite, name="invite"),
    path("invitations/<int:key>", staff.invitation, name="invitation"),
    path("join/<str:token>", staff.join, name="join"),
    path("posts/<str:post>", people.appoint, name="appoint"),
    path("requests/new", views.new, name="new"),
    path("requests/route", views.route, name="route"),
    path("requests/<uuid:key>", views.detail, name="request"),
    path("requests/<uuid:key>/edit", views.edit, name="edit"),
    path("requests/<uuid:key>/withdraw", views.withdraw, name="withdraw"),
    path("requests/<uuid:key>/delete", views.delete, name="delete"),
    path("requests/<uuid:key>/decide", views.decide, name="decide"),
    path("requests/<uuid:key>/ask", views.ask, name="ask"),
    path("requests/<uuid:key>/reply", views.reply, name="reply"),
    path(
        "requests/<uuid:key>/purchase", purchase_views.record, name="purchase"
    ),
    path(
        "requests/<uuid:key>/receipts",
        purchase_views.add_receipt,
        name="add-receipt",
    ),
    path(
        "requests/<uuid:key>/receipts/<int:receipt>",
        purchase_views.receipt,
        name="receipt",
    ),
    path(
        "requests/<uuid:key>/receipts/<int:receipt>/remove",
        purchase_views.remove_receipt,
        name="remove-receipt",
    ),
    path("requests/<uuid:key>/check", purchase_views.check, name="check"),
    path("purchases", purchase_views.purchases_list, name="purchases"),
    path("sign-in", people.sign_in, name="sign-in"),
    path("sign-up", people.sign_up, name="sign-up"),
    # The live site was a demo at this address until December 2026.
    path(
        "demo",
        login_not_required(RedirectView.as_view(pattern_name="requests")),
        name="demo",
    ),
    path("healthz", pages.health, name="health"),
    path("sign-out", LogoutView.as_view(), name="sign-out"),
]
