import pytest

from stream_codec import ChunkedDecodeError, ChunkedDecoder


def test_chunk_extensions_and_uppercase_hex():
    payload = b"A;ext=1;foo=\"bar\"\r\n0123456789\r\n0;last=true\r\n\r\n"
    dec = ChunkedDecoder()
    assert dec.feed(payload) == b"0123456789"
    assert dec.done is True
    assert dec.trailers == {}


def test_byte_by_byte_split_including_crlf_and_trailers():
    wire = (
        b"4;a=1\r\nWiki\r\n"
        b"5\r\npedia\r\n"
        b"e\r\n in\r\n\r\nchunks.\r\n"
        b"0\r\n"
        b"X-Checksum: sha256=deadbeef\r\n"
        b"X-Trace-Id:  req-42  \r\n"
        b"\r\n"
    )
    dec = ChunkedDecoder()
    chunks = [dec.feed(bytes([b])) for b in wire]
    assert b"".join(chunks) == b"Wikipedia in\r\n\r\nchunks."
    assert dec.done is True
    assert dec.trailers == {
        "x-checksum": "sha256=deadbeef",
        "x-trace-id": "req-42",
    }


def test_split_across_crlf_boundary():
    dec = ChunkedDecoder()
    assert dec.feed(b"3\r\nabc\r") == b"abc"
    assert dec.done is False
    assert dec.feed(b"\n2\r\nde\r\n0\r\n\r\n") == b"de"
    assert dec.done is True


def test_malformed_size_raises_chunked_decode_error():
    dec = ChunkedDecoder()
    with pytest.raises(ChunkedDecodeError):
        dec.feed(b"ZZZ\r\nabc\r\n")


def test_missing_crlf_after_chunk_raises():
    dec = ChunkedDecoder()
    with pytest.raises(ChunkedDecodeError):
        dec.feed(b"3\r\nabcXX0\r\n\r\n")


def test_trailing_data_after_done_raises():
    dec = ChunkedDecoder()
    assert dec.feed(b"1\r\nx\r\n0\r\n\r\n") == b"x"
    with pytest.raises(ChunkedDecodeError):
        dec.feed(b"extra")
