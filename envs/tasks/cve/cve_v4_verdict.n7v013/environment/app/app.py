from cvlsim_n7v013_vector import load
from cvlsim_n7v013_marquee import red as red_0
from cvlsim_n7v013_palette import red as red_1


def status(url):
    return load(url)['status']


def banner_0():
    return red_0('ok')


def banner_1():
    return red_1('ok')
