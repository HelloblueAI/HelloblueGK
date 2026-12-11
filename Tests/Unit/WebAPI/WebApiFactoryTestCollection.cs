namespace HelloblueGK.Tests.Unit.WebAPI;

/// <summary>
/// Full <see cref="Microsoft.AspNetCore.Mvc.Testing.WebApplicationFactory{Program}"/> hosts share process-wide
/// SQLite temp files and environment configuration; running them in parallel causes schema races and
/// readiness-fatal startup failures under load.
/// </summary>
[CollectionDefinition("WebApiFactory", DisableParallelization = true)]
public sealed class WebApiFactoryTestCollection;