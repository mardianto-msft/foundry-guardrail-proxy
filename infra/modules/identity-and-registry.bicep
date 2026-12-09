@description('Azure region for identity, registry, and Container Apps environment')
param location string

@description('Resource tags')
param tags object = {}

@description('User-Assigned Managed Identity name')
param identityName string

@description('Azure Container Registry name (globally unique, alphanumeric)')
param containerRegistryName string

@description('Log Analytics workspace name')
param logAnalyticsName string

@description('Container Apps managed environment name')
param containerAppsEnvName string

resource uami 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: identityName
  location: location
  tags: tags
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: containerRegistryName
  location: location
  tags: tags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
  }
}

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logAnalyticsName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource containerAppsEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: containerAppsEnvName
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

output identityId string = uami.id
output identityPrincipalId string = uami.properties.principalId
output identityClientId string = uami.properties.clientId
output containerRegistryId string = acr.id
output containerRegistryName string = acr.name
output containerRegistryLoginServer string = acr.properties.loginServer
output containerAppsEnvId string = containerAppsEnv.id
output containerAppsEnvName string = containerAppsEnv.name
output logAnalyticsId string = logAnalytics.id
