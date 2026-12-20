from cvlsim_y7v013_halyard import load
from cvlsim_y7v013_ascii import red as red_0


def status(url):
    return load(url)['status']


def banner_0():
    return red_0('ok')
