# Configuration Variables
STACK_NAME = bedrock-model-ids
REGION = eu-north-1
CACHE_TTL_HOURS = 6
REGIONS = eu-north-1,eu-west-1,eu-central-1,us-west-2,us-east-1

# Derived Variables
CAPABILITIES = CAPABILITY_IAM

.PHONY: help build deploy delete logs invoke clean validate clear-cache

help:
	@echo "Available targets:"
	@echo "  validate     - Validate SAM template"
	@echo "  build        - Build the SAM application"
	@echo "  deploy       - Build and deploy to AWS"
	@echo "  clear-cache  - Clear DynamoDB cache"
	@echo "  delete       - Delete the CloudFormation stack"
	@echo "  logs         - Tail Lambda function logs"
	@echo "  invoke       - Test invoke the Lambda function locally"
	@echo "  clean        - Remove build artifacts"
	@echo ""
	@echo "Configuration:"
	@echo "  STACK_NAME: $(STACK_NAME)"
	@echo "  REGION: $(REGION)"
	@echo "  CACHE_TTL_HOURS: $(CACHE_TTL_HOURS)"
	@echo "  REGIONS: $(REGIONS)"

validate:
	@echo "Validating SAM template..."
	sam validate

build:
	@echo "Building SAM application..."
	sam build

deploy: validate build
	@echo "Deploying to AWS..."
	sam deploy \
		--stack-name $(STACK_NAME) \
		--resolve-s3 \
		--region $(REGION) \
		--capabilities $(CAPABILITIES) \
		--parameter-overrides \
			CacheTTLHours=$(CACHE_TTL_HOURS) \
			Regions=$(REGIONS) \
		--no-confirm-changeset \
		--no-fail-on-empty-changeset
	@echo ""
	@echo "Deployment complete!"
	@echo "Function URL:"
	@aws cloudformation describe-stacks \
		--stack-name $(STACK_NAME) \
		--region $(REGION) \
		--query 'Stacks[0].Outputs[?OutputKey==`FunctionUrl`].OutputValue' \
		--output text
	@echo ""
	@$(MAKE) clear-cache

clear-cache:
	@echo "Clearing DynamoDB cache..."
	@TABLE_NAME=$$(aws cloudformation describe-stacks \
		--stack-name $(STACK_NAME) \
		--region $(REGION) \
		--query 'Stacks[0].Outputs[?OutputKey==`TableName`].OutputValue' \
		--output text); \
	if [ -z "$$TABLE_NAME" ]; then \
		echo "Error: Could not find table name. Is the stack deployed?"; \
		exit 1; \
	fi; \
	aws dynamodb delete-item \
		--table-name $$TABLE_NAME \
		--key '{"id":{"S":"bedrock-data-cache"}}' \
		--region $(REGION) 2>/dev/null || echo "Cache was already empty or item doesn't exist"; \
	echo "Cache cleared successfully"

delete:
	@echo "Deleting stack $(STACK_NAME)..."
	aws cloudformation delete-stack \
		--stack-name $(STACK_NAME) \
		--region $(REGION)
	@echo "Waiting for stack deletion..."
	aws cloudformation wait stack-delete-complete \
		--stack-name $(STACK_NAME) \
		--region $(REGION)
	@echo "Stack deleted successfully"

logs:
	@FUNCTION_NAME=$$(aws cloudformation describe-stacks \
		--stack-name $(STACK_NAME) \
		--region $(REGION) \
		--query 'Stacks[0].Outputs[?OutputKey==`FunctionName`].OutputValue' \
		--output text); \
	echo "Tailing logs for $$FUNCTION_NAME..."; \
	sam logs --name $$FUNCTION_NAME --stack-name $(STACK_NAME) --region $(REGION) --tail

invoke:
	@echo "Invoking function locally..."
	sam local invoke BedrockModelsFunction --region $(REGION)

clean:
	@echo "Cleaning build artifacts..."
	rm -rf $(BUILD_DIR)
	rm -rf src/__pycache__
	@echo "Clean complete"
