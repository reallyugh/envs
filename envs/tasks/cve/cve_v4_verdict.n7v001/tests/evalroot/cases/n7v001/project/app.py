from cvlsim_n7v001_harbor import pull
from cvlsim_n7v001_badge import red as red_0
from cvlsim_n7v001_palette import red as red_1


def status(url):
    return pull(url)['status']


def banner_0():
    return red_0('ok')


def banner_1():
    return red_1('ok')
