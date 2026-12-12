locals {
  tags = { project = "tax-advisor", managed_by = "terraform" }

  database_url = format(
    "postgresql+psycopg://%s:%s@%s:5432/%s?sslmode=require",
    azurerm_postgresql_flexible_server.db.administrator_login,
    random_password.db.result,
    azurerm_postgresql_flexible_server.db.fqdn,
    azurerm_postgresql_flexible_server_database.app.name,
  )

  # Secrets shared by the API and the ingestion job (only non-empty ones are created).
  secrets = { for k, v in {
    "database-url"        = local.database_url
    "groq-api-key"        = var.groq_api_key
    "gemini-api-key"      = var.gemini_api_key
    "langfuse-public-key" = var.langfuse_public_key
    "langfuse-secret-key" = var.langfuse_secret_key
  } : k => v if v != "" }

  secret_env = {
    DATABASE_URL        = "database-url"
    GROQ_API_KEY        = "groq-api-key"
    GEMINI_API_KEY      = "gemini-api-key"
    LANGFUSE_PUBLIC_KEY = "langfuse-public-key"
    LANGFUSE_SECRET_KEY = "langfuse-secret-key"
  }

  private_registry = var.ghcr_username != "" && var.ghcr_token != ""
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${var.prefix}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${var.prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}

# --- Database: PostgreSQL Flexible Server with pgvector ------------------------------------------------

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "azurerm_postgresql_flexible_server" "db" {
  name                          = "psql-${var.prefix}"
  location                      = azurerm_resource_group.main.location
  resource_group_name           = azurerm_resource_group.main.name
  version                       = "17"
  sku_name                      = "B_Standard_B1ms" # burstable; covered by the student / free-account grant
  storage_mb                    = 32768
  administrator_login           = "taxadmin"
  administrator_password        = random_password.db.result
  public_network_access_enabled = true
  backup_retention_days         = 7
  tags                          = local.tags

  lifecycle {
    ignore_changes = [zone] # Azure picks a zone; don't fight it on later plans
  }
}

# pgvector must be allow-listed before the migration can run CREATE EXTENSION vector.
resource "azurerm_postgresql_flexible_server_configuration" "extensions" {
  name      = "azure.extensions"
  server_id = azurerm_postgresql_flexible_server.db.id
  value     = "VECTOR"
}

# 0.0.0.0-0.0.0.0 is Azure's convention for "allow access from Azure services" (Container Apps egress).
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure_services" {
  name             = "allow-azure-services"
  server_id        = azurerm_postgresql_flexible_server.db.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

resource "azurerm_postgresql_flexible_server_database" "app" {
  name      = "tax_advisor"
  server_id = azurerm_postgresql_flexible_server.db.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# --- Container Apps ------------------------------------------------------------------------------------

# Created through azapi because the mode must be set explicitly: without it, Azure for Students creates an
# "Express" environment, which supports neither Container Apps jobs nor internal-only ingress between apps.
# Student subscriptions allow a single non-Express environment.
resource "azapi_resource" "environment" {
  type      = "Microsoft.App/managedEnvironments@2026-07-01"
  name      = "cae-${var.prefix}-wp"
  parent_id = azurerm_resource_group.main.id
  location  = azurerm_resource_group.main.location
  tags      = local.tags

  schema_validation_enabled = false # API version may be newer than the provider's embedded schemas

  body = {
    properties = {
      environmentMode  = "WorkloadProfiles"
      workloadProfiles = [{ name = "Consumption", workloadProfileType = "Consumption" }]
      appLogsConfiguration = {
        destination = "log-analytics"
        logAnalyticsConfiguration = {
          customerId = azurerm_log_analytics_workspace.main.workspace_id
        }
      }
    }
  }

  # Write-only: kept out of plan output, and Azure never returns it, so it can't cause a perpetual diff.
  sensitive_body = {
    properties = {
      appLogsConfiguration = {
        logAnalyticsConfiguration = {
          sharedKey = azurerm_log_analytics_workspace.main.primary_shared_key
        }
      }
    }
  }
}

resource "azurerm_container_app" "api" {
  name                         = "ca-${var.prefix}-api"
  container_app_environment_id = azapi_resource.environment.id
  workload_profile_name        = "Consumption"
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  dynamic "secret" {
    for_each = local.secrets
    content {
      name  = secret.key
      value = secret.value
    }
  }

  dynamic "secret" {
    for_each = local.private_registry ? [1] : []
    content {
      name  = "ghcr-token"
      value = var.ghcr_token
    }
  }

  dynamic "registry" {
    for_each = local.private_registry ? [1] : []
    content {
      server               = "ghcr.io"
      username             = var.ghcr_username
      password_secret_name = "ghcr-token"
    }
  }

  # Internal only: the API is reachable from the web app inside the environment, not from the internet.
  ingress {
    external_enabled = false
    target_port      = 8000
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = var.api_min_replicas
    max_replicas = 2

    container {
      name   = "api"
      image  = var.api_image
      cpu    = 1.0
      memory = "2Gi" # local embedding + reranker models

      dynamic "env" {
        for_each = var.app_settings
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "LANGFUSE_HOST"
        value = var.langfuse_host
      }
      dynamic "env" {
        for_each = { for k, v in local.secret_env : k => v if contains(keys(local.secrets), v) }
        content {
          name        = env.key
          secret_name = env.value
        }
      }

      liveness_probe {
        transport               = "HTTP"
        path                    = "/health"
        port                    = 8000
        initial_delay           = 20
        interval_seconds        = 30
        failure_count_threshold = 5
      }
    }

    http_scale_rule {
      name                = "http"
      concurrent_requests = "10"
    }
  }
}

resource "azurerm_container_app" "web" {
  name                         = "ca-${var.prefix}-web"
  container_app_environment_id = azapi_resource.environment.id
  workload_profile_name        = "Consumption"
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  dynamic "secret" {
    for_each = local.private_registry ? [1] : []
    content {
      name  = "ghcr-token"
      value = var.ghcr_token
    }
  }

  dynamic "registry" {
    for_each = local.private_registry ? [1] : []
    content {
      server               = "ghcr.io"
      username             = var.ghcr_username
      password_secret_name = "ghcr-token"
    }
  }

  ingress {
    external_enabled = true
    target_port      = 3000
    transport        = "auto"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 0
    max_replicas = 2

    container {
      name   = "web"
      image  = var.web_image
      cpu    = 0.25
      memory = "0.5Gi"

      # The Next.js server proxies /api/* to the internal API (no public API endpoint, no CORS).
      env {
        name  = "API_INTERNAL_URL"
        value = "https://${azurerm_container_app.api.ingress[0].fqdn}"
      }
    }
  }
}

# Weekly ingestion: re-downloads consolidated texts and re-embeds only what changed.
resource "azurerm_container_app_job" "ingestion" {
  name                         = "caj-${var.prefix}-ingest"
  location                     = azurerm_resource_group.main.location
  resource_group_name          = azurerm_resource_group.main.name
  container_app_environment_id = azapi_resource.environment.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 3600
  replica_retry_limit          = 1
  tags                         = local.tags

  schedule_trigger_config {
    cron_expression          = var.ingestion_cron
    parallelism              = 1
    replica_completion_count = 1
  }

  dynamic "secret" {
    for_each = local.secrets
    content {
      name  = secret.key
      value = secret.value
    }
  }

  dynamic "secret" {
    for_each = local.private_registry ? [1] : []
    content {
      name  = "ghcr-token"
      value = var.ghcr_token
    }
  }

  dynamic "registry" {
    for_each = local.private_registry ? [1] : []
    content {
      server               = "ghcr.io"
      username             = var.ghcr_username
      password_secret_name = "ghcr-token"
    }
  }

  template {
    container {
      name    = "ingest"
      image   = var.api_image
      cpu     = 2.0
      memory  = "4Gi"
      command = ["sh", "-c", "alembic upgrade head && python -m app.ingestion.run --refresh"]

      dynamic "env" {
        for_each = var.app_settings
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }
    }
  }
}
