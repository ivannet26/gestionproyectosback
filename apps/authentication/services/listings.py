from django.db.models import Q

from apps.pagination import cursor_page
from apps.workers.models import Worker
from apps.workers.services.areas import area_summaries
from ..models import RecoveryRequest


def search_people(queryset, search, prefix):
    for word in search.split():
        queryset = queryset.filter(
            Q(**{prefix + "first_names__icontains": word})
            | Q(**{prefix + "last_names__icontains": word})
            | Q(**{prefix + "email__icontains": word})
        )
    return queryset


def account_snapshots(accounts):
    areas = area_summaries(accounts)
    return [
        {
            "id": user.pk, "name": f"{user.first_names} {user.last_names}",
            "email": user.email, "role": user.global_role, "active": user.active,
            "delivery_status": user.invitation.delivery_status if hasattr(user, "invitation") else "pending",
            **areas[user.pk],
        }
        for user in accounts
    ]


def account_page(user, query):
    accounts = Worker.objects.select_related("invitation")
    accounts = search_people(accounts, query["search"], "")
    if "active" in query:
        accounts = accounts.filter(active=query["active"])
    return cursor_page(accounts, query=query, user=user, resource="accounts", serialize=account_snapshots)


def recovery_page(user, query):
    requests = RecoveryRequest.objects.select_related("user")
    requests = search_people(requests, query["search"], "user__")
    return cursor_page(
        requests, query=query, user=user, resource="recoveries", oldest=True,
        serialize=lambda rows: [
            {"id": entry.pk, "name": f"{entry.user.first_names} {entry.user.last_names}",
             "email": entry.user.email, "requested_at": entry.requested_at,
             "resolved_at": entry.resolved_at}
            for entry in rows
        ],
    )
