from cvlsim_q7v010_nimbus import request
from cvlsim_q7v010_glyph import red as red_0


def status(url):
    return request(url)['status']


def banner_0():
    return red_0('ok')
