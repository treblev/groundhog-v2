"""Publish the age of the last successful S3 write. Failed reads leave a gap."""
import os
from datetime import datetime, timezone

import boto3


def handler(event, context):
    response = boto3.client("s3").head_object(
        Bucket=os.environ["BUCKET"], Key=os.environ["KEY"]
    )
    age = max(0, (datetime.now(timezone.utc) - response["LastModified"]).total_seconds())
    boto3.client("cloudwatch").put_metric_data(
        Namespace=os.environ["NAMESPACE"],
        MetricData=[{"MetricName": "AgeSeconds", "Value": age, "Unit": "Seconds"}],
    )
