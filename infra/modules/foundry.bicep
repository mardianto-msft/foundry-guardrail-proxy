@description('Azure region for Microsoft Foundry resources')
param location string

@description('Resource tags')
param tags object = {}

@description('Foundry (AIServices) account name')
param accountName string

@description('Microsoft Foundry project name')
param projectName string = 'guardrails-project'

@description('Custom Foundry RAI policy name')
param raiPolicyName string = 'custom-guardrail-policy'

@description('Deployment name for Microsoft-Decision-1.1')
param decisionDeploymentName string = 'guardrail-decision-1-1'

@description('Deployment name for primary backend chat LLM')
param llmDeploymentName string = 'gpt-6-luna'

@description('Primary backend chat LLM model version')
param llmModelVersion string = '2026-09-22'

@description('Deployment name for secondary/canary backend chat LLM')
param secondaryLlmDeploymentName string = 'gpt-6-sol'

@description('Secondary backend chat LLM model version')
param secondaryLlmModelVersion string = '2026-09-22'

resource foundryAccount 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: accountName
  location: location
  tags: tags
  kind: 'AIServices'
  sku: {
    name: 'S0'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    allowProjectManagement: true
    customSubDomainName: accountName
    publicNetworkAccess: 'Enabled'
  }
}

resource foundryProject 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  parent: foundryAccount
  name: projectName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: projectName
    description: 'Microsoft Foundry project hosting guardrail and chat LLM deployments.'
  }
}

resource raiPolicy 'Microsoft.CognitiveServices/accounts/raiPolicies@2025-06-01' = {
  parent: foundryAccount
  name: raiPolicyName
  dependsOn: [
    foundryProject
  ]
  properties: {
    basePolicyName: 'Microsoft.DefaultV2'
    mode: 'Asynchronous_filter'
    contentFilters: [
      {
        name: 'Hate'
        enabled: true
        blocking: false
        severityThreshold: 'Medium'
        source: 'Prompt'
      }
      {
        name: 'Hate'
        enabled: true
        blocking: true
        severityThreshold: 'Medium'
        source: 'Completion'
      }
      {
        name: 'Sexual'
        enabled: true
        blocking: false
        severityThreshold: 'Medium'
        source: 'Prompt'
      }
      {
        name: 'Sexual'
        enabled: true
        blocking: true
        severityThreshold: 'Medium'
        source: 'Completion'
      }
      {
        name: 'Violence'
        enabled: true
        blocking: false
        severityThreshold: 'Medium'
        source: 'Prompt'
      }
      {
        name: 'Violence'
        enabled: true
        blocking: true
        severityThreshold: 'Medium'
        source: 'Completion'
      }
      {
        name: 'Selfharm'
        enabled: true
        blocking: false
        severityThreshold: 'Medium'
        source: 'Prompt'
      }
      {
        name: 'Selfharm'
        enabled: true
        blocking: true
        severityThreshold: 'Medium'
        source: 'Completion'
      }
      {
        name: 'Jailbreak'
        enabled: true
        blocking: false
        source: 'Prompt'
      }
      {
        name: 'Indirect Attack'
        enabled: true
        blocking: false
        source: 'Prompt'
      }
    ]
  }
}

resource decisionDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundryAccount
  name: decisionDeploymentName
  sku: {
    name: 'GlobalStandard'
    capacity: 100
  }
  properties: {
    model: {
      format: 'Microsoft'
      name: 'Microsoft-Decision-1.1'
      version: '1'
    }
  }
  dependsOn: [
    raiPolicy
  ]
}

resource llmDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundryAccount
  name: llmDeploymentName
  sku: {
    name: 'GlobalStandard'
    capacity: 50
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: llmDeploymentName
      version: llmModelVersion
    }
    raiPolicyName: raiPolicy.name
  }
  dependsOn: [
    decisionDeployment
  ]
}

resource secondaryLlmDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundryAccount
  name: secondaryLlmDeploymentName
  sku: {
    name: 'GlobalStandard'
    capacity: 50
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: secondaryLlmDeploymentName
      version: secondaryLlmModelVersion
    }
    raiPolicyName: raiPolicy.name
  }
  dependsOn: [
    llmDeployment
  ]
}

output accountId string = foundryAccount.id
output accountName string = foundryAccount.name
output endpoint string = foundryAccount.properties.endpoint
output projectId string = foundryProject.id
output projectName string = foundryProject.name
output projectEndpoint string = 'https://${accountName}.services.ai.azure.com/api/projects/${foundryProject.name}'
output raiPolicyName string = raiPolicy.name
output decisionDeploymentName string = decisionDeployment.name
output llmDeploymentName string = llmDeployment.name
output secondaryLlmDeploymentName string = secondaryLlmDeployment.name
