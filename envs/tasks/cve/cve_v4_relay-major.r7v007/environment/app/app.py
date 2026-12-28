from cvlsim_r7v007_vector import get_status, describe
from cvlsim_r7v007_badge import red as red_0
from cvlsim_r7v007_glyph import red as red_1


def status(url):
    return get_status(url)


def health_line(url):
    return describe(url)


def banner_0():
    return red_0('ok')


def banner_1():
    return red_1('ok')
