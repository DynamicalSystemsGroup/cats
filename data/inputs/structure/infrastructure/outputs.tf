output "docker_compose_minio_durable_id" {
  description = "Identifier of the shared durable MinIO start."
  value       = shell_script.docker_compose_minio_durable.id
}

output "minio_durable_endpoint_host" {
  description = "Shared durable MinIO S3 API on the host."
  value       = "http://127.0.0.1:9130"
  depends_on  = [shell_script.docker_compose_minio_durable]
}

output "minio_durable_bucket" {
  value = local.minio_durable_bucket
}

output "minio_durable_access_key" {
  value     = local.minio_durable_root_user
  sensitive = true
}

output "minio_durable_secret_key" {
  value     = local.minio_durable_root_password
  sensitive = true
}

output "minio_durable_container_name" {
  value = local.minio_durable_container_name
}
