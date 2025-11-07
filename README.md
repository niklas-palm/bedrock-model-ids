# Bedrock Model IDs API

Multi-region Lambda function that aggregates AWS Bedrock models and cross-region inference profiles across multiple AWS regions, with DynamoDB caching.

## Features

- Queries multiple AWS regions in parallel (default: eu-north-1, eu-west-1, eu-central-1, us-west-2, us-east-1)
- Shows which models are available in which regions
- Lists all inference profiles with regional availability
- 6-hour DynamoDB cache with TTL
- Browser-friendly HTML with interactive table showing model availability
- Clean JSON API for programmatic access
- Fully serverless with Function URL

## Prerequisites

- AWS CLI configured with appropriate credentials
- AWS SAM CLI installed
- Python 3.12
- Permissions for Bedrock, Lambda, DynamoDB, and CloudFormation

## Quick Start

### 1. Deploy

```bash
make deploy
```

The Function URL will be displayed after deployment. SAM will automatically create an S3 bucket for deployment artifacts.

### 2. Access

Open the Function URL in your browser for formatted HTML output, or use curl/API clients for JSON.

## Configuration

Edit variables at the top of the `Makefile`:

```makefile
STACK_NAME = bedrock-model-ids
REGION = eu-north-1                  # Deployment region
CACHE_TTL_HOURS = 6                  # Cache duration
REGIONS = eu-north-1,eu-west-1,eu-central-1,us-west-2,us-east-1  # Regions to query
```

The `REGION` variable controls where the Lambda is deployed, while `REGIONS` controls which regions are queried for Bedrock data.

## Make Targets

```bash
make help        # Show all available commands
make validate    # Validate SAM template
make build       # Build the application
make deploy      # Build and deploy to AWS
make clear-cache # Clear DynamoDB cache (force fresh data on next request)
make logs        # Tail Lambda logs
make delete      # Delete the stack
make clean       # Remove build artifacts
```

## Project Structure

```
bedrock-model-ids/
├── Makefile           # Build and deployment orchestration
├── template.yaml      # SAM template
├── README.md
└── src/
    ├── app.py         # Lambda function code
    └── requirements.txt
```

## Response Format

### Browser Output
Interactive HTML page showing:
- Region overview cards with model/profile counts per region
- Sortable table of all models with regional availability badges
- Which regions each model is available in
- Full JSON data available in collapsible section

### API Output
```json
{
  "cached": false,
  "cache_ttl_hours": 6,
  "timestamp": "2025-11-07T...",
  "regions_queried": ["eu-north-1", "eu-west-1", ...],
  "summary_by_region": {
    "eu-north-1": {
      "foundation_models_count": 45,
      "inference_profiles_count": 28
    },
    ...
  },
  "foundation_models": {
    "total_unique_models": 65,
    "by_provider": {
      "Anthropic": [
        {
          "modelId": "anthropic.claude-3-5-sonnet-20241022-v2:0",
          "modelName": "Claude 3.5 Sonnet v2",
          "region_count": 5,
          "available_in_regions": ["eu-central-1", "eu-north-1", ...]
        }
      ]
    },
    "by_model_id": {
      "anthropic.claude-3-5-sonnet-20241022-v2:0": {
        "modelName": "Claude 3.5 Sonnet v2",
        "providerName": "Anthropic",
        "available_in_regions": ["eu-central-1", ...],
        "region_count": 5,
        "details_by_region": { ... }
      }
    }
  },
  "inference_profiles": {
    "total_unique_profiles": 85,
    "by_profile_id": { ... }
  }
}
```

## Cost Optimization

- DynamoDB on-demand billing (minimal cost)
- Lambda charged per request (after free tier)
- 6-hour cache reduces Bedrock API calls across all regions
- Parallel region queries minimize latency
- No NAT Gateway or VPC costs
- Increased memory (512 MB) for faster parallel execution

## Cleanup

```bash
make delete
```
