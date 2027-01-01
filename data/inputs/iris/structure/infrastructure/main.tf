terraform {
  required_providers {
    shell = {
      source  = "scottwinkler/shell"
      version = "1.7.10"
    }
  }
}

# Shared durable MinIO is specified once under data/inputs/structure.
module "structure_shared_minio_durable" {
  source = "../../../structure/infrastructure"
}

locals {
  # Pinned so Docker Compose names stay stable for MinIO facets.
  compose_project_name = "iris"

  # Scratch MinIO (Structure lifetime) — distinct from durable below.
  minio_scratch_compose        = "${path.module}/minio_scratch_compose.yaml"
  minio_scratch_bucket         = "cats-scratch"
  minio_scratch_root_user      = "cats-scratch"
  minio_scratch_root_password  = "cats-scratch-secret"
  # Fixed by compose project/service ("iris-minio_scratch-1").
  minio_scratch_container_name = "${local.compose_project_name}-minio_scratch-1"
  # Scratch ILM soft expire (Structure destroy down -v remains the hard floor).
  minio_scratch_expire_days = 7

  minio_durable_bucket = "cats-durable"
}

# Scratch MinIO (Structure lifetime): Ray job landing destined for CAS/egress.
# Published to the host at 127.0.0.1:9000; Ray pods reach it via the kind
# Docker network gateway (see root-level data.docker_network.kind).
resource "shell_script" "docker_compose_minio_scratch" {
  lifecycle_commands {
    create = <<-EOF
      #!/bin/bash
      set -e
      docker-compose -p ${local.compose_project_name} -f ${local.minio_scratch_compose} up -d --wait
      for i in $(seq 1 30); do
        curl -sf http://127.0.0.1:9000/minio/health/ready >/dev/null 2>&1 && break
        sleep 1
      done
      # MinIO's root user already works directly as an S3 access/secret
      # key pair. Bootstrap scratch bucket + ILM expire (soft); Structure
      # destroy down -v remains the hard floor for scratch only.
      # --network container:... attaches to the scratch container's own
      # network namespace, so 127.0.0.1 here resolves to that container
      # regardless of host networking support.
      docker run --rm --network container:${local.minio_scratch_container_name} --entrypoint /bin/sh minio/mc \
        -c "mc alias set local http://127.0.0.1:9000 ${local.minio_scratch_root_user} ${local.minio_scratch_root_password} && mc mb -p local/${local.minio_scratch_bucket} && (mc ilm rule add --expire-days ${local.minio_scratch_expire_days} local/${local.minio_scratch_bucket} || mc ilm add --expiry-days ${local.minio_scratch_expire_days} local/${local.minio_scratch_bucket} || true)"
    EOF
    delete = <<-EOF
      #!/bin/bash
      # -v removes structure_minio_scratch_data so Structure destroy clears
      # parallel-write scratch. Must not touch the shared durable volume.
      docker-compose -p ${local.compose_project_name} -f ${local.minio_scratch_compose} down -v || true
    EOF
  }
}

# Iris Entity Relationship bucket on the shared durable daemon.
resource "shell_script" "durable_er_bucket" {
  depends_on = [module.structure_shared_minio_durable]

  lifecycle_commands {
    create = <<-EOF
      #!/bin/bash
      set -e
      if docker network inspect kind >/dev/null 2>&1; then
        docker network connect kind ${module.structure_shared_minio_durable.minio_durable_container_name} >/dev/null 2>&1 || true
      fi
      docker run --rm --network container:${module.structure_shared_minio_durable.minio_durable_container_name} --entrypoint /bin/sh minio/mc \
        -c "mc alias set local http://127.0.0.1:9000 ${nonsensitive(module.structure_shared_minio_durable.minio_durable_access_key)} ${nonsensitive(module.structure_shared_minio_durable.minio_durable_secret_key)} && mc mb -p local/${local.minio_durable_bucket}"
    EOF
    delete = <<-EOF
      #!/bin/bash
      true
    EOF
  }
}
