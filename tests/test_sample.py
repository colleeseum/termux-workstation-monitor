from dataclasses import fields

from workstation_monitor.cli import Sample


def test_sample_schema_contains_health_metrics() -> None:
    names = {field.name for field in fields(Sample)}
    assert {
        "cpu_utilization_pct",
        "mem_available_kb",
        "swap_used_kb",
        "swap_in_pages",
        "swap_out_pages",
        "io_pressure_some_avg10",
        "storage_free_bytes",
        "chromium_read_bytes",
        "chromium_write_bytes",
        "cpu_max_millic",
        "gpu_millic",
        "battery_millic",
        "usb_millic",
    } <= names
