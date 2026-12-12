terraform {
  required_version = ">= 1.7.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

locals {
  name_prefix = "${var.project_name}-${var.environment}"
  common_tags = {
    Project     = var.project_name
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

# ── KMS & Encrypted S3 Document Bucket ────────────────────────────────────────
resource "aws_kms_key" "documents" {
  description             = "${local.name_prefix} S3 + RDS + Secrets encryption key"
  deletion_window_in_days = 30
  enable_key_rotation     = true
  tags                    = local.common_tags
}

resource "aws_s3_bucket" "documents" {
  bucket = "${local.name_prefix}-documents-${var.aws_account_id}"
  tags   = local.common_tags
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.documents.arn
    }
  }
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ── ECR Repositories (API, Web, BullMQ Worker) ───────────────────────────────
resource "aws_ecr_repository" "api" {
  name                 = "${local.name_prefix}-api"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
  tags = local.common_tags
}

resource "aws_ecr_repository" "web" {
  name                 = "${local.name_prefix}-web"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
  tags = local.common_tags
}

# ── Secrets Manager (Production Runtime Secrets) ─────────────────────────────
resource "aws_secretsmanager_secret" "runtime" {
  name       = "${local.name_prefix}/runtime-secrets"
  kms_key_id = aws_kms_key.documents.arn
  tags       = local.common_tags
}

# ── RDS PostgreSQL 16 (Multi-Tenant RLS + pgvector ready) ────────────────────
resource "aws_db_subnet_group" "main" {
  name       = "${local.name_prefix}-db-subnets"
  subnet_ids = var.private_subnet_ids
  tags       = local.common_tags
}

resource "aws_db_instance" "postgres" {
  identifier             = "${local.name_prefix}-pg"
  engine                 = "postgres"
  engine_version         = "16.4"
  instance_class         = var.db_instance_class
  allocated_storage      = 50
  max_allocated_storage  = 250
  storage_encrypted      = true
  kms_key_id             = aws_kms_key.documents.arn
  db_name                = "vla"
  username               = "vla_owner"
  password               = var.db_master_password
  db_subnet_group_name   = aws_db_subnet_group.main.name
  multi_az               = var.environment == "production"
  backup_retention_period = 14
  deletion_protection    = var.environment == "production"
  skip_final_snapshot    = var.environment != "production"
  tags                   = local.common_tags
}

# ── ElastiCache Redis (Cache + BullMQ Queue) ─────────────────────────────────
resource "aws_elasticache_subnet_group" "redis" {
  name       = "${local.name_prefix}-redis-subnets"
  subnet_ids = var.private_subnet_ids
}

resource "aws_elasticache_cluster" "redis" {
  cluster_id           = "${local.name_prefix}-redis"
  engine               = "redis"
  engine_version       = "7.1"
  node_type            = var.redis_node_type
  num_cache_nodes      = 1
  port                 = 6379
  subnet_group_name    = aws_elasticache_subnet_group.redis.name
  tags                 = local.common_tags
}

# ── ECS Fargate Cluster (API, Next.js Web, BullMQ Worker, Qdrant Vector DB) ──
resource "aws_ecs_cluster" "main" {
  name = "${local.name_prefix}-cluster"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  tags = local.common_tags
}

resource "aws_cloudwatch_log_group" "ecs" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 30
  tags              = local.common_tags
}
