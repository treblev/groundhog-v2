terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}
provider "aws" {
  region              = "us-east-2"
  profile             = "groundhog"
  allowed_account_ids = [var.account_id]
}
variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Use the 12-digit AWS project account ID."
  }
}
variable "enabled" {
  type    = bool
  default = false
}
locals {
  name      = "groundhog-heartbeat"
  key       = "heartbeat/host-01"
  namespace = "Groundhog/Heartbeat"
  metric    = "AgeSeconds"
  alarms    = { stale = "groundhog-heartbeat-stale", missing = "groundhog-heartbeat-checker-unavailable" }
}
