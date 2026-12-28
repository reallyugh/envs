from cvlsim_k7v010_gimbal import fetch_one
from cvlsim_k7v010_ribbon import red as red_0


def status(url):
    return fetch_one(url)['status']


def banner_0():
    return red_0('ok')
