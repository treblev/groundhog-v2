import {
  to = aws_sns_topic.alerts
  id = "arn:aws:sns:us-east-2:${var.account_id}:${local.name}"
}

resource "aws_sns_topic" "alerts" {
  name = local.name
  lifecycle {
    prevent_destroy = true
  }
}
resource "aws_sns_topic_policy" "alerts" {
  arn = aws_sns_topic.alerts.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow", Principal = { AWS = "arn:aws:iam::${var.account_id}:root" }
        Action   = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:DeleteTopic"]
        Resource = aws_sns_topic.alerts.arn
      },
      {
        Effect = "Allow", Principal = { Service = "cloudwatch.amazonaws.com" }
        Action = "sns:Publish", Resource = aws_sns_topic.alerts.arn
        Condition = {
          StringEquals = { "aws:SourceAccount" = var.account_id }
          ArnEquals    = { "aws:SourceArn" = [for name in values(local.alarms) : "arn:aws:cloudwatch:us-east-2:${var.account_id}:alarm:${name}"] }
        }
      }
    ]
  })
}
# The email subscription is managed in the AWS console.
resource "aws_cloudwatch_metric_alarm" "heartbeat" {
  for_each            = local.alarms
  alarm_name          = each.value
  namespace           = local.namespace
  metric_name         = local.metric
  period              = 300
  statistic           = each.key == "stale" ? "Maximum" : "SampleCount"
  comparison_operator = each.key == "stale" ? "GreaterThanOrEqualToThreshold" : "LessThanThreshold"
  threshold           = each.key == "stale" ? 900 : 1
  evaluation_periods  = each.key == "stale" ? 1 : 2
  treat_missing_data  = each.key == "stale" ? "ignore" : "breaching"
  actions_enabled     = var.enabled
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
  depends_on          = [aws_sns_topic_policy.alerts]
}
