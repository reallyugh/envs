from stream_codec import ChunkedDecoder


def test_single_chunk_smoke():
    dec = ChunkedDecoder()
    assert dec.feed(b"5\r\nhello\r\n0\r\n\r\n") == b"hello"
    assert dec.done is True
