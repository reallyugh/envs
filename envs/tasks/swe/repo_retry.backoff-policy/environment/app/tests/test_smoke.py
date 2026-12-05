from retry_kit import retry


def test_success_first_try():
    assert retry(lambda: 42, sleep=lambda s: None) == 42
