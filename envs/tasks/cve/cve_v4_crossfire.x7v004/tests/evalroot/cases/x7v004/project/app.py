from cvlsim_x7v004_quartz import fetch
from cvlsim_x7v004_vortex import Client
from cvlsim_x7v004_ribbon import red as red_0


def feed_status(url):
    return fetch(url)['status']


_api = Client('https://api.example.test')


def api_status(path):
    return _api.query(path)['status']


def api_alive(path):
    return _api.ping(path)['status'] == 200


def banner_0():
    return red_0('ok')
