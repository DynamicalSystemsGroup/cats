output "docker_compose_minio_scratch_id" {
  description = "Identifier of the shell_script resource that brings up scratch MinIO; used by module.plant's depends_on to sequence after this module."
  value       = shell_script.docker_compose_minio_scratch.id
}

# --- Scratch MinIO (Structure lifetime) ---

output "minio_scratch_endpoint_host" {
  description = "Scratch MinIO S3 API on the host."
  value       = "http://127.0.0.1:9000"
  depends_on  = [shell_script.docker_compose_minio_scratch]
}

output "minio_scratch_bucket" {
  value = local.minio_scratch_bucket
}

output "minio_scratch_access_key" {
  value     = local.minio_scratch_root_user
  sensitive = true
}

output "minio_scratch_secret_key" {
  value     = local.minio_scratch_root_password
  sensitive = true
}

# --- Durable Entity Relationship MinIO (Node lifetime) ---

output "minio_durable_endpoint_host" {
  description = "Shared durable MinIO S3 API on the host."
  value       = module.structure_shared_minio_durable.minio_durable_endpoint_host
}

output "minio_durable_bucket" {
  value      = local.minio_durable_bucket
  depends_on = [shell_script.durable_er_bucket]
}

output "minio_durable_access_key" {
  value     = module.structure_shared_minio_durable.minio_durable_access_key
  sensitive = true
}

output "minio_durable_secret_key" {
  value     = module.structure_shared_minio_durable.minio_durable_secret_key
  sensitive = true
}
