"""Shared authorization for editing an agency's business request."""


def may_edit_request(user, request_obj):
    member = getattr(user, "membership", None)
    return bool(
        user.is_authenticated and user.is_active
        and member and member.active
        and member.agency_id == request_obj.agency_id
        and (request_obj.owner_id == user.pk or member.role == "manager")
    )
