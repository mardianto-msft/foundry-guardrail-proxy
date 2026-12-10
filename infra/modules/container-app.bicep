@description('Azure region')
param location string

@description('Resource tags')
param tags object = {}

@description('Container App name')
param appName string

@description('Container Apps Managed Environment resource ID')
param containerAppsEnvId string

@description('User-Assigned Managed Identity resource ID')
param identityId string

@description('User-Assigned Managed Identity client ID (used by DefaultAzureCredential)')
param identityClientId string

@description('ACR login server')
param containerRegistryLoginServer string

@description('Container image to deploy (defaults to public bootstrap image on initial provision)')
param imageName string = ''

@description('Foundry endpoint URL')
param foundryEndpoint string

@description('Microsoft-Decision-1.1 deployment name')
param decisionDeploymentName string

@description('Backend chat LLM deployment name')
param llmDeploymentName string

@description('Azure OpenAI API version')
param openaiApiVersion string = '2024-10-21'

@description('Foundry account name')
param foundryAccountName string

@description('Custom Foundry RAI policy name')
param raiPolicyName string

@description('Default guardrail action (annotate or block)')
param defaultAction string = 'annotate'

@description('Guardrail confidence threshold')
param confidenceThreshold string = '0.50'

@description('System instruction passed to Microsoft-Decision-1.1 (sourced from GUARDRAIL_CLASSIFIER_INSTRUCTIONS)')
param classifierInstructions string = 'Classify the user prompt into the single most accurate guardrail category based on each category\'s criteria.'

var effectiveImage = !empty(imageName)
  ? imageName
  : 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  tags: union(tags, {
    'azd-service-name': 'guardrail-api'
  })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppsEnvId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: containerRegistryLoginServer
          identity: identityId
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'guardrail-api'
          image: effectiveImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            {
              name: 'AZURE_CLIENT_ID'
              value: identityClientId
            }
            {
              name: 'AZURE_FOUNDRY_ENDPOINT'
              value: foundryEndpoint
            }
            {
              name: 'AZURE_DECISION_DEPLOYMENT'
              value: decisionDeploymentName
            }
            {
              name: 'AZURE_LLM_DEPLOYMENT'
              value: llmDeploymentName
            }
            {
              name: 'AZURE_OPENAI_API_VERSION'
              value: openaiApiVersion
            }
            {
              name: 'AZURE_SUBSCRIPTION_ID'
              value: subscription().subscriptionId
            }
            {
              name: 'AZURE_RESOURCE_GROUP'
              value: resourceGroup().name
            }
            {
              name: 'AZURE_FOUNDRY_ACCOUNT'
              value: foundryAccountName
            }
            {
              name: 'AZURE_RAI_POLICY_NAME'
              value: raiPolicyName
            }
            {
              name: 'GUARDRAIL_DEFAULT_ACTION'
              value: defaultAction
            }
            {
              name: 'GUARDRAIL_CONFIDENCE_THRESHOLD'
              value: confidenceThreshold
            }
            {
              name: 'GUARDRAIL_CLASSIFIER_INSTRUCTIONS'
              value: classifierInstructions
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 3
      }
    }
  }
}

output appName string = containerApp.name
output fqdn string = containerApp.properties.configuration.ingress.fqdn
output uri string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
