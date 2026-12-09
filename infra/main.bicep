targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Name of the azd environment (used to generate resource names)')
param environmentName string

@minLength(1)
@description('Primary Azure region for all resources')
param location string

@description('Optional Entra ID principal ID of the deployer for local CLI/test access')
param principalId string = ''

@description('Existing container image name passed by azd on subsequent provisions')
param guardrailApiImageName string = ''

var abbrs = {
  resourceGroup: 'rg-'
  foundryAccount: 'aif-'
  containerRegistry: 'acr'
  managedIdentity: 'id-'
  logAnalytics: 'log-'
  containerAppsEnv: 'cae-'
  containerApp: 'ca-'
}

var resourceToken = toLower(uniqueString(subscription().id, environmentName, location))
var tags = {
  'azd-env-name': environmentName
}

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: '${abbrs.resourceGroup}${environmentName}'
  location: location
  tags: tags
}

module foundry './modules/foundry.bicep' = {
  name: 'foundry'
  scope: rg
  params: {
    location: location
    tags: tags
    accountName: '${abbrs.foundryAccount}${resourceToken}'
    raiPolicyName: 'edu-guardrail-policy'
    decisionDeploymentName: 'guardrail-decision-1-1'
    llmDeploymentName: 'gpt-6-luna'
    llmModelVersion: '2026-09-22'
  }
}

module identityAndRegistry './modules/identity-and-registry.bicep' = {
  name: 'identity-and-registry'
  scope: rg
  params: {
    location: location
    tags: tags
    identityName: '${abbrs.managedIdentity}guardrail-${resourceToken}'
    containerRegistryName: '${abbrs.containerRegistry}${resourceToken}'
    logAnalyticsName: '${abbrs.logAnalytics}${resourceToken}'
    containerAppsEnvName: '${abbrs.containerAppsEnv}${resourceToken}'
  }
}

// RBAC module depends ONLY on foundry + identityAndRegistry, NOT on containerApp.
// This prevents ACR 401 token exchange failures during initial Container App provisioning.
module rbac './modules/rbac.bicep' = {
  name: 'rbac'
  scope: rg
  params: {
    containerRegistryName: identityAndRegistry.outputs.containerRegistryName
    foundryAccountName: foundry.outputs.accountName
    appPrincipalId: identityAndRegistry.outputs.identityPrincipalId
    deployerPrincipalId: principalId
  }
}

module containerApp './modules/container-app.bicep' = {
  name: 'container-app'
  scope: rg
  params: {
    location: location
    tags: tags
    appName: '${abbrs.containerApp}guardrail-${resourceToken}'
    containerAppsEnvId: identityAndRegistry.outputs.containerAppsEnvId
    identityId: identityAndRegistry.outputs.identityId
    identityClientId: identityAndRegistry.outputs.identityClientId
    containerRegistryLoginServer: identityAndRegistry.outputs.containerRegistryLoginServer
    imageName: guardrailApiImageName
    foundryEndpoint: foundry.outputs.endpoint
    decisionDeploymentName: foundry.outputs.decisionDeploymentName
    llmDeploymentName: foundry.outputs.llmDeploymentName
    foundryAccountName: foundry.outputs.accountName
    raiPolicyName: foundry.outputs.raiPolicyName
  }
  dependsOn: [
    rbac
  ]
}

output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_RESOURCE_GROUP string = rg.name
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = identityAndRegistry.outputs.containerRegistryLoginServer
output AZURE_CONTAINER_REGISTRY_NAME string = identityAndRegistry.outputs.containerRegistryName
output AZURE_FOUNDRY_ENDPOINT string = foundry.outputs.endpoint
output AZURE_FOUNDRY_ACCOUNT string = foundry.outputs.accountName
output AZURE_DECISION_DEPLOYMENT string = foundry.outputs.decisionDeploymentName
output AZURE_LLM_DEPLOYMENT string = foundry.outputs.llmDeploymentName
output AZURE_RAI_POLICY_NAME string = foundry.outputs.raiPolicyName
output GUARDRAIL_API_NAME string = containerApp.outputs.appName
output GUARDRAIL_API_URL string = containerApp.outputs.uri
