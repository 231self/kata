## 1. Durable storage and reads

- [x] Add the run model and forward migration, list/detail/history routes, and a disposable SQLite restart test with ordering and error assertions [requirement:1]
- [x] Add the state needed for chain, artifacts, approvals, outcome, diffs, and spec progress, and test each route against linked runs over HTTP [requirement:2]
- [x] Add ordered workflow event reads and separate live runner output, and test cursors and terminal stream closure over HTTP [requirement:3]
- [x] Add workspace storage and registration, and test discovery after restart and rejected paths over HTTP [requirement:4]
- [x] Add feedback storage, submission, and reads, and test persistence and run scoping over HTTP [requirement:5]
