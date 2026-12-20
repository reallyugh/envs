from cvlsim_x7v000_keystone import pull
from cvlsim_x7v000_harbor import Client
from cvlsim_x7v000_sparkle import red as red_0


def feed_status(url):
    return pull(url)['status']


_api = Client('https://api.example.test')


def api_status(path):
    return _api.ping(path)['status']


def api_alive(path):
    return _api.fetch(path)['status'] == 200


def banner_0():
    return red_0('ok')
