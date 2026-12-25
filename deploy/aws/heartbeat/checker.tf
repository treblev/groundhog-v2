resource "aws_s3_bucket" "heartbeat" {
  bucket_prefix = "groundhog-heartbeat-"
}
resource "aws_s3_bucket_public_access_block" "heartbeat" {
  bucket                  = aws_s3_bucket.heartbeat.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_server_side_encryption_configuration" "heartbeat" {
  bucket = aws_s3_bucket.heartbeat.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
resource "aws_cloudwatch_log_group" "checker" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 7
}
resource "aws_iam_role" "checker" {
  name = "${local.name}-checker"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}
resource "aws_iam_role_policy" "checker" {
  role = aws_iam_role.checker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.heartbeat.arn}/${local.key}" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.checker.arn}:*" },
      { Effect = "Allow", Action = "cloudwatch:PutMetricData", Resource = "*", Condition = { StringEquals = { "cloudwatch:namespace" = local.namespace } } }
    ]
  })
}
data "archive_file" "checker" {
  type        = "zip"
  source_file = "${path.module}/checker.py"
  output_path = "${path.module}/checker.zip"
}
resource "aws_lambda_function" "checker" {
  function_name    = local.name
  role             = aws_iam_role.checker.arn
  runtime          = "python3.13"
  handler          = "checker.handler"
  filename         = data.archive_file.checker.output_path
  source_code_hash = data.archive_file.checker.output_base64sha256
  timeout          = 20
  environment {
    variables = {
      BUCKET    = aws_s3_bucket.heartbeat.id
      KEY       = local.key
      NAMESPACE = local.namespace
    }
  }
  depends_on = [aws_iam_role_policy.checker]
}
resource "aws_iam_role" "scheduler" {
  name = "${local.name}-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.account_id }
        ArnEquals    = { "aws:SourceArn" = "arn:aws:scheduler:us-east-2:${var.account_id}:schedule-group/default" }
      }
    }]
  })
}
resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.checker.arn }]
  })
}
resource "aws_scheduler_schedule" "checker" {
  name                = local.name
  schedule_expression = "rate(5 minutes)"
  state               = var.enabled ? "ENABLED" : "DISABLED"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.checker.arn
    role_arn = aws_iam_role.scheduler.arn
    retry_policy {
      maximum_event_age_in_seconds = 180
      maximum_retry_attempts       = 1
    }
  }
  depends_on = [aws_iam_role_policy.scheduler]
}
output "bucket" {
  value = aws_s3_bucket.heartbeat.id
}
