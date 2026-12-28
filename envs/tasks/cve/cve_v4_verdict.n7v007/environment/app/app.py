from cvlsim_n7v007_nimbus import probe
from cvlsim_n7v007_marquee import red as red_0
from cvlsim_n7v007_palette import red as red_1


def status(url):
    return probe(url)['status']


def banner_0():
    return red_0('ok')


def banner_1():
    return red_1('ok')
