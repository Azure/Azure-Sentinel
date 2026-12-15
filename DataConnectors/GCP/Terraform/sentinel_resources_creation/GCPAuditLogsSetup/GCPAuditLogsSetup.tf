terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "3.73.0"
    }
  }

  required_version = ">= 0.15.0"
}

data "google_project" "project" {}

variable "topic-name" {
  type    = string
  default = "sentinel-auditlogs-topic"
  description = "Pub/Sub topic name. This script manages sentinel-auditlogs-topic or the legacy sentinel-topic; any other name must already exist."
}

variable "organization-id" {
  type    = string
  default = ""
  description = "Organization id"
}

resource "google_project_service" "enable-logging-api" {
  service = "logging.googleapis.com"
  project = data.google_project.project.project_id
}

locals {
  audit_log_filter = <<-EOT
    (log_id("cloudaudit.googleapis.com/activity") OR
     log_id("cloudaudit.googleapis.com/data_access") OR
     log_id("cloudaudit.googleapis.com/system_event") OR
     log_id("cloudaudit.googleapis.com/policy") OR
     log_id("cloudaudit.googleapis.com/access_transparency"))
  EOT
}

resource "google_pubsub_topic" "sentinel-topic" {
  count = contains(["sentinel-auditlogs-topic", "sentinel-topic"], var.topic-name) ? 1 : 0
  name = var.topic-name
  project = data.google_project.project.project_id
}

resource "google_pubsub_subscription" "sentinel-subscription" {
  project = data.google_project.project.project_id
  name  = "sentinel-subscription-auditlogs"
  topic = var.topic-name
  depends_on = [google_pubsub_topic.sentinel-topic]
}

resource "google_logging_project_sink" "sentinel-sink" {
  project = data.google_project.project.project_id
  count = var.organization-id == "" ? 1 : 0
  name = "audit-logs-sentinel-sink"
  destination = "pubsub.googleapis.com/projects/${data.google_project.project.project_id}/topics/${var.topic-name}"
  filter = local.audit_log_filter
  depends_on = [google_pubsub_topic.sentinel-topic]
  unique_writer_identity = true
}

resource "google_logging_organization_sink" "sentinel-organization-sink" {
  count = var.organization-id == "" ? 0 : 1
  name   = "audit-logs-organization-sentinel-sink"
  org_id = var.organization-id
  destination = "pubsub.googleapis.com/projects/${data.google_project.project.project_id}/topics/${var.topic-name}"
  filter = local.audit_log_filter
  depends_on = [google_pubsub_topic.sentinel-topic]
  include_children = true
}

resource "google_project_iam_binding" "log-writer" {
  count = var.organization-id == "" ? 1 : 0
  project = data.google_project.project.project_id
  role = "roles/pubsub.publisher"

  members = [
    google_logging_project_sink.sentinel-sink[0].writer_identity
  ]
}

resource "google_project_iam_binding" "log-writer-organization" {
  count = var.organization-id == "" ? 0 : 1
  project = data.google_project.project.project_id
  role = "roles/pubsub.publisher"

  members = [
    google_logging_organization_sink.sentinel-organization-sink[0].writer_identity
  ]
}

output "An_output_message"{
  value = "Please copy the following values to Sentinel"
}

output "GCP_project_id" {
  value       = data.google_project.project.project_id
}

output "GCP_project_number" {
  value       = data.google_project.project.number
}

output "GCP_subscription_name" {
  value       = google_pubsub_subscription.sentinel-subscription.name
}