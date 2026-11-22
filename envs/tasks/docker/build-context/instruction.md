# docker build fails for the hello image

`docker build -t hello:1 /work/app` fails. Fix the build so that

    docker build -t hello:1 /work/app && docker run --rm hello:1

prints `hello from container`.

Don't move, rename or edit `scripts/hello.sh`.
