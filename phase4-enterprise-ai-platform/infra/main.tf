terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

variable "project_id" {
  type        = string
  description = "GCP Project ID"
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "gateway_image" {
  type        = string
  description = "Container image URI in Google Artifact Registry"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# 1. Dedicated least-privilege Service Account (IAM)
resource "google_service_account" "gateway_sa" {
  account_id   = "enterprise-ai-gateway-sa"
  display_name = "Enterprise AI Platform Gateway Runtime SA"
}

# 2. Serverless Cloud Run deployment with autoscaling & Secret Manager keys
resource "google_cloud_run_v2_service" "ai_gateway" {
  name     = "enterprise-ai-gateway"
  location = var.region

  template {
    service_account = google_service_account.gateway_sa.email

    scaling {
      min_instance_count = 1
      max_instance_count = 10
    }

    containers {
      image = var.gateway_image

      ports {
        container_port = 8080
      }

      env {
        name = "GEMINI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = "gemini-api-key"
            version = "latest"
          }
        }
      }

      env {
        name = "ANTHROPIC_API_KEY"
        value_source {
          secret_key_ref {
            secret  = "anthropic-api-key"
            version = "latest"
          }
        }
      }
    }
  }
}
