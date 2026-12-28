from cvlsim_n7v009_trellis import pull
from cvlsim_n7v009_marquee import red as red_0


def status(url):
    return pull(url)['status']


def banner_0():
    return red_0('ok')
