output "web_url" {
  description = "Public URL of the app."
  value       = "https://${azurerm_container_app.web.ingress[0].fqdn}"
}

output "api_internal_fqdn" {
  description = "Internal FQDN of the API (reachable only inside the Container Apps environment)."
  value       = azurerm_container_app.api.ingress[0].fqdn
}

output "postgres_fqdn" {
  value = azurerm_postgresql_flexible_server.db.fqdn
}

output "ingestion_job_name" {
  description = "Run the first ingestion manually: az containerapp job start -n <this> -g <resource group>."
  value       = azurerm_container_app_job.ingestion.name
}

output "resource_group" {
  value = azurerm_resource_group.main.name
}
