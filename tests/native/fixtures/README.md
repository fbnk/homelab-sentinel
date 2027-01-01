# Immutable native runner test fixture

The gzip file contains the concatenated 16 runtime blobs of commit
`6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9`, in the exact order of the
embedded `RUNTIME` table in `../bootstrap.sh`. This is test data only;
it is not executed, imported, or extracted to an installation. The
offline tests check the size and Git blob ID of every slice against the
unchanged stager manifest and combine them with the current three
runner sources (also verified by the real stager).

To regenerate, obtain the exact public commit locally, read each path
using `git show <pinned-commit>:<path>` in manifest order, verify its
size and Git blob ID, concatenate the bytes, and compress using
`gzip.compress(payload, compresslevel=9, mtime=0)`. Do not regenerate
from the current working tree or update the immutable runtime pin to
make CI green. The checked-in fixture makes these tests independent of
checkout depth, git archive exports, and subsequent runtime changes.
