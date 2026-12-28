from cvlsim_q7v002_halyard import request
from cvlsim_q7v002_ribbon import red as red_0
from cvlsim_q7v002_ascii import red as red_1


def status(url):
    return request(url)['status']


def banner_0():
    return red_0('ok')


def banner_1():
    return red_1('ok')
