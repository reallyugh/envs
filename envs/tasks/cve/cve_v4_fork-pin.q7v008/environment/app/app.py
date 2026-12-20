from cvlsim_q7v008_gimbal import request
from cvlsim_q7v008_palette import red as red_0


def status(url):
    return request(url)['status']


def banner_0():
    return red_0('ok')
