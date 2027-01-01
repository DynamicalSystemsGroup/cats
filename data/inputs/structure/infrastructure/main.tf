terraform {
  required_providers {
    shell = {
      source  = "scottwinkler/shell"
      version = "1.7.10"
    }
  }
}

locals {
  compose_project_name = "shared"

  minio_durable_compose        = "${path.module}/minio_durable_compose.yaml"
  minio_durable_bucket         = "shared-durable"
  minio_durable_root_user      = "shared-durable"
  minio_durable_root_password  = "shared-durable-secret"
  minio_durable_container_name = "minio-durable"
}

# Shared durable MinIO. Node-lifetime; Structure destroy must not wipe the volume.
resource "shell_script" "docker_compose_minio_durable" {
  lifecycle_commands {
    create = <<-EOF
      #!/bin/bash
      set -e
      docker network inspect cats-shared >/dev/null 2>&1 || docker network create cats-shared
      docker-compose -p ${local.compose_project_name} -f ${local.minio_durable_compose} up -d --wait
      # Ray pods reach published ports through the kind gateway only when the
      # container is on the kind network. Flexo can start before kind exists.
      if docker network inspect kind >/dev/null 2>&1; then
        docker network connect kind ${local.minio_durable_container_name} >/dev/null 2>&1 || true
      fi
      for i in $(seq 1 30); do
        curl -sf http://127.0.0.1:9130/minio/health/ready >/dev/null 2>&1 && break
        sleep 1
      done
      docker run --rm --network container:${local.minio_durable_container_name} --entrypoint /bin/sh minio/mc \
        -c "mc alias set local http://127.0.0.1:9000 ${local.minio_durable_root_user} ${local.minio_durable_root_password} && mc mb -p local/${local.minio_durable_bucket}"
    EOF
    delete = <<-EOF
      #!/bin/bash
      # Node-lifetime: do not remove structure_shared_minio_durable_data.
      true
    EOF
  }
}
