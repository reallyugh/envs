# The greet image ignores its arguments

The image `greet:1` is built from `/work/greet`. `docker run --rm greet:1 Ada` should print `hello Ada`, and `docker run --rm greet:1` with no argument should print `hello world`. Right now it always prints `hello world`.

Fix the image (rebuild it as `greet:1`). Don't edit `greet.sh`.
