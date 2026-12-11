# Deployment (Azure for Students)

Everything runs on free / student-credit services: Azure Container Apps (consumption plan, scale to zero),
PostgreSQL Flexible Server B1ms, Log Analytics, and images on GHCR.

```
internet ──► web (Next.js, public) ──/api/* proxy──► api (FastAPI, internal only) ──► Postgres + pgvector
                                                      ▲
                       ingestion job (weekly cron) ───┘   models baked into the api image
```

## One-time setup

Requires the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) and Terraform ≥ 1.9.

```bash
az login
SUB=$(az account show --query id -o tsv)
LOC=polandcentral   # student subscriptions restrict regions; check: az policy assignment list

# 0. Register the resource providers (new subscriptions start with them unregistered)
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.DBforPostgreSQL Microsoft.Storage; do
  az provider register --namespace $p
done

# 1. Remote Terraform state
az group create -n rg-tfstate -l $LOC
az storage account create -n <unique-name> -g rg-tfstate -l $LOC --sku Standard_LRS --min-tls-version TLS1_2
az storage container create -n tfstate --account-name <unique-name> --auth-mode login

# 2. GitHub Actions identity (OIDC, no stored Azure passwords)
APP=$(az ad app create --display-name tax-advisor-deploy --query appId -o tsv)
az ad sp create --id $APP
az role assignment create --assignee $APP --role Contributor --scope /subscriptions/$SUB
az role assignment create --assignee $APP --role "Storage Blob Data Contributor" \
  --scope $(az storage account show -n <unique-name> -g rg-tfstate --query id -o tsv)
az ad app federated-credential create --id $APP --parameters '{
  "name": "github-production",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<owner>/tax-advisor:environment:production",
  "audiences": ["api://AzureADTokenExchange"]
}'
```

3. In the GitHub repository settings:
   - **Environment** `production`: add yourself as a required reviewer, so every deploy needs approval.
   - **Secrets**: `AZURE_CLIENT_ID` (= `$APP`), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `GROQ_API_KEY`;
     optionally `GEMINI_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `GHCR_USERNAME` +
     `GHCR_TOKEN` (read:packages) while the GHCR packages are private. Alternatively, make the two packages
     public and skip these.
   - **Variables**: `TFSTATE_RESOURCE_GROUP=rg-tfstate`, `TFSTATE_STORAGE_ACCOUNT=<unique-name>`, optionally
     `AZURE_LOCATION`.

## Deploy

1. Push to `main`. The *Deploy* workflow builds `tax-advisor-api` (with the embedding and reranker models
   baked in) and `tax-advisor-web` and pushes them to GHCR, tagged with the commit SHA.
2. Run *Deploy* manually (Actions → Deploy → Run workflow) and approve the `production` environment. Terraform
   plans and applies, then smoke-tests the public URL.
3. First time only, load the knowledge base (afterwards the weekly job keeps it current):
   ```bash
   az containerapp job start -n caj-taxadvisor-ingest -g rg-taxadvisor
   az containerapp job execution list -n caj-taxadvisor-ingest -g rg-taxadvisor -o table
   ```

Locally instead of CI: `cd infra/terraform && cp terraform.tfvars.example terraform.tfvars` (fill in), then
`terraform init -backend-config=...` (or remove the `backend` block for local state) and `terraform apply`.

## Costs and limits

- Container Apps consumption: monthly free grant (vCPU-seconds, GiB-seconds, 2M requests). Both apps scale to
  zero, so an idle portfolio costs nothing. The trade-off is a cold start of ~20–40 s for the API (loading
  the models).
- PostgreSQL B1ms + 32 GB storage: covered by the free-account / student allowance for 12 months; otherwise
  roughly €15/month. Stop it when not demoing: `az postgres flexible-server stop -n psql-taxadvisor -g rg-taxadvisor`.
- Log Analytics: pay per GB ingested, 30-day retention. Negligible at demo traffic.
- LLM: Groq free tier (see the main README for quotas).

Tear down everything: `terraform destroy` (the state storage account is separate and stays).
