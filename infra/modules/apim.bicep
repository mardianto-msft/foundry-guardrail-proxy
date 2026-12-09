@description('Azure region')
param location string

@description('Resource tags')
param tags object = {}

@description('APIM service name (globally unique)')
param apimName string

@description('Application Insights resource name')
param appInsightsName string

@description('Log Analytics workspace resource ID')
param logAnalyticsId string

@description('APIM SKU name (StandardV2 or BasicV2)')
@allowed([
  'BasicV2'
  'StandardV2'
])
param skuName string = 'StandardV2'

@description('Publisher email for APIM service')
param publisherEmail string = 'admin@contoso.com'

@description('Publisher organization name for APIM service')
param publisherName string = 'Foundry Guardrails'

@description('Foundry resource endpoint URL (e.g. https://<account>.cognitiveservices.azure.com/)')
param foundryEndpoint string

@description('Primary Foundry chat LLM deployment name')
param primaryLlmDeploymentName string = 'gpt-6-luna'

@description('Secondary/canary Foundry chat LLM deployment name')
param secondaryLlmDeploymentName string = 'gpt-6-sol'

@description('Traffic weight for primary deployment in pool-edu-tutor (0-100)')
param primaryWeight int = 90

@description('Traffic weight for secondary deployment in pool-edu-tutor (0-100)')
param secondaryWeight int = 10

@description('Guardrail evaluation microservice base URL (Container App URI)')
param guardrailApiUrl string

@description('Custom Foundry RAI policy name')
param raiPolicyName string = 'custom-guardrail-policy'

@description('Azure OpenAI API version')
param openaiApiVersion string = '2024-10-21'

var cleanFoundryEndpoint = endsWith(foundryEndpoint, '/')
  ? substring(foundryEndpoint, 0, length(foundryEndpoint) - 1)
  : foundryEndpoint

var cleanGuardrailUrl = endsWith(guardrailApiUrl, '/')
  ? substring(guardrailApiUrl, 0, length(guardrailApiUrl) - 1)
  : guardrailApiUrl

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalyticsId
  }
}

resource apim 'Microsoft.ApiManagement/service@2024-05-01' = {
  name: apimName
  location: location
  tags: tags
  sku: {
    name: skuName
    capacity: 1
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publisherEmail: publisherEmail
    publisherName: publisherName
  }
}

resource apimLogger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = {
  parent: apim
  name: 'appinsights-logger'
  properties: {
    loggerType: 'applicationInsights'
    resourceId: appInsights.id
    credentials: {
      instrumentationKey: appInsights.properties.InstrumentationKey
    }
  }
}

resource nvGuardrailUrl 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = {
  parent: apim
  name: 'guardrail-api-url'
  properties: {
    displayName: 'guardrail-api-url'
    value: cleanGuardrailUrl
    secret: false
  }
}

resource nvRaiPolicy 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = {
  parent: apim
  name: 'rai-policy-name'
  properties: {
    displayName: 'rai-policy-name'
    value: raiPolicyName
    secret: false
  }
}

resource nvOpenAiApiVersion 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = {
  parent: apim
  name: 'openai-api-version'
  properties: {
    displayName: 'openai-api-version'
    value: openaiApiVersion
    secret: false
  }
}

// Primary Foundry LLM backend with circuit breaker on 429/5xx
resource backendPrimary 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'backend-gpt-6-luna'
  properties: {
    description: 'Primary Microsoft Foundry LLM deployment (${primaryLlmDeploymentName})'
    url: '${cleanFoundryEndpoint}/openai/deployments/${primaryLlmDeploymentName}'
    protocol: 'http'
    circuitBreaker: {
      rules: [
        {
          name: 'foundry-429-5xx-breaker'
          failureCondition: {
            count: 3
            errorReasons: [
              'Server errors'
            ]
            interval: 'PT1M'
            statusCodeRanges: [
              {
                min: 429
                max: 429
              }
              {
                min: 500
                max: 599
              }
            ]
          }
          tripDuration: 'PT1M'
          acceptRetryAfter: true
        }
      ]
    }
  }
}

// Secondary/canary Foundry LLM backend with circuit breaker on 429/5xx
resource backendSecondary 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'backend-gpt-6-sol'
  properties: {
    description: 'Secondary/canary Microsoft Foundry LLM deployment (${secondaryLlmDeploymentName})'
    url: '${cleanFoundryEndpoint}/openai/deployments/${secondaryLlmDeploymentName}'
    protocol: 'http'
    circuitBreaker: {
      rules: [
        {
          name: 'foundry-429-5xx-breaker'
          failureCondition: {
            count: 3
            errorReasons: [
              'Server errors'
            ]
            interval: 'PT1M'
            statusCodeRanges: [
              {
                min: 429
                max: 429
              }
              {
                min: 500
                max: 599
              }
            ]
          }
          tripDuration: 'PT1M'
          acceptRetryAfter: true
        }
      ]
    }
  }
}

// Backend Pool supporting hot-swap, weighted canary rollout, and automatic failover
resource backendPool 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'pool-edu-tutor'
  properties: {
    description: 'Weighted & circuit-breaker-protected Foundry LLM pool for logical alias edu-tutor'
    type: 'Pool'
    pool: {
      services: [
        {
          id: backendPrimary.id
          priority: 1
          weight: primaryWeight
        }
        {
          id: backendSecondary.id
          priority: 1
          weight: secondaryWeight
        }
      ]
    }
  }
}

// OpenAI-compatible AI Gateway API exposed to applications
resource aiGatewayApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'ai-gateway'
  properties: {
    displayName: 'Foundry AI Gateway (Guardrailed OpenAI API)'
    description: 'OpenAI-compatible AI Gateway with 3-layer guardrails and seamless Foundry model switching.'
    path: 'ai/v1'
    protocols: [
      'https'
    ]
    subscriptionRequired: false
  }
}

resource chatCompletionsOp 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: aiGatewayApi
  name: 'chat-completions'
  properties: {
    displayName: 'Chat Completions'
    method: 'POST'
    urlTemplate: '/chat/completions'
    description: 'OpenAI-compatible chat completions protected by 3-layer guardrails and APIM Backend Pool.'
  }
}

resource chatCompletionsPolicy 'Microsoft.ApiManagement/service/apis/operations/policies@2024-05-01' = {
  parent: chatCompletionsOp
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('../policies/ai-gateway-policy.xml')
  }
  dependsOn: [
    nvGuardrailUrl
    nvRaiPolicy
    nvOpenAiApiVersion
    backendPool
  ]
}

resource modelsOp 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: aiGatewayApi
  name: 'list-models'
  properties: {
    displayName: 'List Logical Models'
    method: 'GET'
    urlTemplate: '/models'
    description: 'Returns logical model aliases exposed by APIM.'
  }
}

resource modelsPolicy 'Microsoft.ApiManagement/service/apis/operations/policies@2024-05-01' = {
  parent: modelsOp
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('../policies/models-policy.xml')
  }
}

resource apiDiagnostic 'Microsoft.ApiManagement/service/apis/diagnostics@2024-05-01' = {
  parent: aiGatewayApi
  name: 'applicationinsights'
  properties: {
    loggerId: apimLogger.id
    alwaysLog: 'allErrors'
    httpCorrelationProtocol: 'W3C'
    sampling: {
      samplingType: 'fixed'
      percentage: 100
    }
  }
}

output apimName string = apim.name
output apimPrincipalId string = apim.identity.principalId
output gatewayUrl string = apim.properties.gatewayUrl
output openaiBaseUrl string = '${apim.properties.gatewayUrl}/ai/v1'
