"""Tests never reach the SCATS store on S3: it is switched off unless a test switches it on."""
import os

os.environ["SCATS_S3_SUBSYSTEM_STATUS_PREFIX"] = "off"
os.environ["SCATS_S3_STRATEGIC_MONITOR_PREFIX"] = "off"
