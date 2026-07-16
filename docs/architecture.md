# Architecture

The application is organized around a typed `Sample` model.

1. Collectors read Linux and Android interfaces such as `/proc`, `/sys/class/thermal`, and process files.
2. The CLI coordinates collection and daemon lifecycle.
3. Samples are appended to CSV using dataclass field order as the schema.
4. Threshold evaluation compares configured warning and critical levels with persistent prior states.
5. State transitions create events, optional desktop notifications, and critical snapshots.
6. Reports aggregate the existing CSV history without requiring the daemon to be running.

The collector layer deliberately returns zero for unavailable metrics. Android kernels and permissions vary between devices, so one unavailable sensor should not invalidate the complete sample.
