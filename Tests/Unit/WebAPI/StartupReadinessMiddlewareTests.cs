using HB_NLP_Research_Lab.WebAPI.Middleware;
using Microsoft.AspNetCore.Http;

namespace HelloblueGK.Tests.Unit.WebAPI;

public sealed class StartupReadinessMiddlewareTests
{
    [Theory]
    [InlineData("/Health")]
    [InlineData("/health")]
    public void IsLivenessHealthRequest_MatchesBasicHealthOnly(string path)
    {
        StartupReadinessMiddleware.IsLivenessHealthRequest(path).Should().BeTrue();
    }

    [Theory]
    [InlineData("/Health/detailed")]
    [InlineData("/api/v1/systemhealth/comprehensive")]
    [InlineData("/")]
    public void IsLivenessHealthRequest_RejectsNonLivenessPaths(string path)
    {
        StartupReadinessMiddleware.IsLivenessHealthRequest(path).Should().BeFalse();
    }
}
