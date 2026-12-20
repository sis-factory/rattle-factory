`permissions` is the program built from `rattle/permissions`, for x86-64 Linux. It is kept here because
building it takes the Rattle compiler and 16 GB of memory. `rattle/prove.sh` does that, and GitHub runs
it on every change. `SHA256SUMS` says which
sources it was built from, and a test fails if they have changed since.

Built by a full Bazel build with all proofs, from github.com/anthropics/rattle at commit
3237c1496bb7566637d2bacf51c67d8c984d4e56. A second build gave exactly the same file. It contains parts
of Rattle's library, which `LICENSE` and `NOTICE` are about.
