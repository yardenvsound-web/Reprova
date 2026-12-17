"""The runner waits out network drops and expired sessions instead of crashing (09.12.2026)."""
import httpx
import pytest
from postgrest.exceptions import APIError

from reprova_runner.resilience import Recovery, is_auth_expired, is_transient

JWT_EXPIRED = APIError({"message": "JWT expired", "code": "PGRST303", "hint": None, "details": None})


class Fake:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def make(reauth=None):
    waits = []
    reauth = reauth or Fake([])
    return Recovery(reauth, sleep=waits.append), waits, reauth


def test_expired_jwt_is_auth_expired_and_transient():
    assert is_auth_expired(JWT_EXPIRED)
    assert is_transient(JWT_EXPIRED)


@pytest.mark.parametrize("exc", [
    httpx.ConnectTimeout("Operation timed out"),
    httpx.ConnectError("Connection reset by peer"),
    httpx.ReadTimeout("read"),
    ConnectionResetError(54, "reset"),
])
def test_network_errors_are_transient(exc):
    assert is_transient(exc)
    assert not is_auth_expired(exc)


@pytest.mark.parametrize("exc", [
    APIError({"message": "permission denied", "code": "42501", "hint": None, "details": None}),
    KeyError("id"),
    ValueError("bad"),
])
def test_other_errors_are_not_transient(exc):
    assert not is_transient(exc)


def test_step_that_works_returns_its_result():
    rec, waits, reauth = make()
    assert rec.run(lambda: 7) == (True, 7)
    assert waits == [] and reauth.calls == 0


def test_expired_jwt_waits_and_signs_in_again():
    rec, waits, reauth = make()
    step = Fake([JWT_EXPIRED])
    assert rec.run(step) == (False, None)
    assert waits == [5.0] and reauth.calls == 1
    assert rec.run(step) == (True, "ok")
    assert rec.failures == 0


def test_network_drop_waits_longer_each_time_up_to_the_cap():
    rec, waits, _ = make()
    step = Fake([httpx.ConnectError("x")] * 9)
    for _ in range(9):
        assert rec.run(step) == (False, None)
    assert waits == [5, 10, 20, 40, 80, 160, 300, 300, 300]


def test_success_resets_the_wait():
    rec, waits, _ = make()
    step = Fake([httpx.ConnectError("x"), httpx.ConnectError("x")])
    rec.run(step); rec.run(step); rec.run(step)
    rec.run(Fake([httpx.ConnectError("x")]))
    assert waits == [5, 10, 5]


def test_other_error_still_ends_the_loop():
    rec, waits, reauth = make()
    with pytest.raises(KeyError):
        rec.run(Fake([KeyError("id")]))
    assert waits == [] and reauth.calls == 0


def test_sign_in_failing_on_the_network_is_retried_later():
    rec, waits, reauth = make(Fake([httpx.ConnectError("still down")]))
    assert rec.run(Fake([httpx.ConnectError("down")])) == (False, None)
    assert reauth.calls == 1
    assert rec.run(Fake([])) == (True, "ok")


def test_sign_in_rejected_ends_the_loop():
    class AuthApiError(Exception):
        pass
    rec, _, _ = make(Fake([AuthApiError("Invalid login credentials")]))
    with pytest.raises(AuthApiError):
        rec.run(Fake([JWT_EXPIRED]))
