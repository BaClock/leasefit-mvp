"""Explicit client settings for tests focused on engineering and finance."""

from django.test import Client


class AllCandidatesClient(Client):
    """Legacy catalog tests intentionally inspect excluded candidates as well."""
    def get(self, path, data=None, **kwargs):
        if path.split("?")[0].endswith(("/objects", "/analysis")):
            data = {"show_excluded": "1", **(data or {})}
        return super().get(path, data, **kwargs)


def technical_profile(req):
    if not req.business_format:
        req.business_format = "other.individual"
    req.business_answers = {
        **req.business_answers,
        "selection": {
            "area_min": "1", "area_max": "10000",
            "preferred": ["retail", "catering", "office", "warehouse", "manufacturing", "free_purpose", "service"],
            "conditional": [], "excluded": [], "customer_access": False, "storage": False,
            "loading": False, "truck": False, "engineering": [], "source": "Явные условия синтетического клиента для тестов инженерии и финансов",
        },
    }
    if req.business_format == "food.bakery":
        req.business_format = "food.bakery_retail"
    req.save(update_fields=["business_answers", "business_format"])
    return req
