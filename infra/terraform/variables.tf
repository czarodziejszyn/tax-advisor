variable "subscription_id" {
  description = "Azure subscription (Azure for Students)."
  type        = string
}

variable "location" {
  description = "Azure region. Student subscriptions restrict regions by policy; fall back to e.g. germanywestcentral or swedencentral if polandcentral is not allowed."
  type        = string
  default     = "polandcentral"
}

variable "prefix" {
  description = "Name prefix for all resources (lowercase letters and digits)."
  type        = string
  default     = "taxadvisor"
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,15}$", var.prefix))
    error_message = "3-16 lowercase letters/digits, starting with a letter."
  }
}

variable "api_image" {
  description = "API container image, e.g. ghcr.io/<owner>/tax-advisor-api:<git-sha>."
  type        = string
}

variable "web_image" {
  description = "Web container image, e.g. ghcr.io/<owner>/tax-advisor-web:<git-sha>."
  type        = string
}

variable "ghcr_username" {
  description = "GitHub user for pulling private GHCR images. Leave empty if the packages are public."
  type        = string
  default     = ""
}

variable "ghcr_token" {
  description = "GitHub token with read:packages (only for private images)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "api_min_replicas" {
  description = "0 = scale to zero (free, but the first request waits for a cold start that loads the models)."
  type        = number
  default     = 0
}

variable "app_settings" {
  description = "Non-secret API settings (model choices etc.), passed as environment variables."
  type        = map(string)
  default = {
    LLM_MODEL       = "groq/openai/gpt-oss-120b"
    JUDGE_MODEL     = "groq/qwen/qwen3.8-27b"
    GUARD_MODEL     = "groq/openai/gpt-oss-20b"
    EMBEDDING_MODEL = "local/intfloat/multilingual-e5-small"
    EMBEDDING_DIM   = "384"
    RERANK_MODEL    = "local/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    HF_HUB_OFFLINE  = "1" # models are baked into the image; skip Hugging Face lookups on cold start
  }
}

variable "groq_api_key" {
  type      = string
  sensitive = true
  default   = ""
}

variable "gemini_api_key" {
  type      = string
  sensitive = true
  default   = ""
}

variable "langfuse_public_key" {
  type      = string
  sensitive = true
  default   = ""
}

variable "langfuse_secret_key" {
  type      = string
  sensitive = true
  default   = ""
}

variable "langfuse_host" {
  type    = string
  default = "https://cloud.langfuse.com"
}

variable "ingestion_cron" {
  description = "When the ingestion job re-checks ISAP for new consolidated texts (UTC)."
  type        = string
  default     = "0 3 * * 1"
}
