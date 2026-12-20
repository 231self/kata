## 1. Feature lifecycle

- [x] Implement feature intake and queued persistence; test successful intake and rejected requests over HTTP [requirement:1]
- [x] Wire workflow execution and real adapters with a test-only deterministic fixture; test exact-candidate evidence and the pending approval gate over HTTP [requirement:2]
- [x] Record approval or decline and verified patch handoff; test persistence, stale and duplicate decisions, and no workspace mutation over HTTP [requirement:3]
- [x] Wire approved apply/commit and mapped progress; test both handoffs and failure behavior over HTTP with disposable repositories [requirement:4]
- [x] Wire draft PR publication and test the repository preflight and recorded URL over HTTP using a deterministic adapter [requirement:5]
