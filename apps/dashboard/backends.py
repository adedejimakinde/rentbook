"""Sign-in for staff that ignores capital letters in the username."""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class CaseInsensitiveUsernameBackend(ModelBackend):
    """``Joy`` and ``joy`` reach the same account.

    An exact match wins. If older accounts differ only by case and none matches exactly, the
    name is ambiguous and sign-in is refused.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if username is not None and password is not None:
            username = self._stored_username(username)
        return super().authenticate(request, username=username, password=password)

    @staticmethod
    def _stored_username(username):
        names = list(
            get_user_model()
            .objects.filter(username__iexact=username)
            .values_list("username", flat=True)[:2]
        )
        return names[0] if len(names) == 1 else username
