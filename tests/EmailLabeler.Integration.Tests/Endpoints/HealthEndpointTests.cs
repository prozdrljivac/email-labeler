using System.Net;
using EmailLabeler.Integration.Tests.Fixtures;
using WireMock.Admin.Mappings;
using Xunit;

namespace EmailLabeler.Integration.Tests.Endpoints;

[Collection(GmailCollection.Name)]
public class HealthEndpointTests
{
    private readonly WireMockGmailFixture _fixture;

    public HealthEndpointTests(WireMockGmailFixture fixture)
    {
        _fixture = fixture;
    }

    [Fact]
    public async Task Health_WhenGmailReachable_ReturnsOkWithCheckDetails()
    {
        var ct = TestContext.Current.CancellationToken;
        await _fixture.AdminApi.ResetMappingsAsync(null, ct);
        await _fixture.AdminApi.DeleteRequestsAsync(ct);

        // Stub the lightweight connectivity probe (users.getProfile).
        await _fixture.AdminApi.PostMappingAsync(new MappingModel
        {
            Request = new RequestModel { Methods = ["GET"], Path = "/gmail/v1/users/me/profile" },
            Response = new ResponseModel
            {
                StatusCode = 200,
                BodyAsJson = new { emailAddress = "user@gmail.com", messagesTotal = 1 }
            }
        }, ct);

        await using var factory = new CustomWebApplicationFactory { WireMockBaseUrl = _fixture.BaseUrl };
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health", ct);

        // Gmail healthy; watch-renewal degraded (no renewal yet) → overall non-failing → 200.
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("application/json", response.Content.Headers.ContentType?.MediaType);
        var body = await response.Content.ReadAsStringAsync(ct);
        Assert.Contains("gmail", body);
        Assert.Contains("watch-renewal", body);
    }

    [Fact]
    public async Task Health_WhenGmailUnreachable_ReturnsServiceUnavailable()
    {
        var ct = TestContext.Current.CancellationToken;
        await _fixture.AdminApi.ResetMappingsAsync(null, ct);
        await _fixture.AdminApi.DeleteRequestsAsync(ct);

        // No profile stub → WireMock 404 → Gmail connectivity check fails → overall unhealthy.
        await using var factory = new CustomWebApplicationFactory { WireMockBaseUrl = _fixture.BaseUrl };
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health", ct);

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    [Fact]
    public async Task Liveness_StaysHealthyEvenWhenGmailUnreachable()
    {
        var ct = TestContext.Current.CancellationToken;
        await _fixture.AdminApi.ResetMappingsAsync(null, ct);
        await _fixture.AdminApi.DeleteRequestsAsync(ct);

        // No Gmail stubs: /health would be 503, but liveness runs no dependency checks.
        await using var factory = new CustomWebApplicationFactory { WireMockBaseUrl = _fixture.BaseUrl };
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health/live", ct);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task Liveness_ReturnsPlainTextHealthyBody()
    {
        var ct = TestContext.Current.CancellationToken;
        await _fixture.AdminApi.ResetMappingsAsync(null, ct);

        await using var factory = new CustomWebApplicationFactory { WireMockBaseUrl = _fixture.BaseUrl };
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health/live", ct);

        // Characterization for the Python port: the default ASP.NET writer emits text/plain "Healthy".
        Assert.Equal("text/plain", response.Content.Headers.ContentType?.MediaType);
        Assert.Equal("Healthy", await response.Content.ReadAsStringAsync(ct));
    }

    [Fact]
    public async Task Health_ResponseBody_UsesCamelCaseKeysAndPascalCaseStatuses()
    {
        var ct = TestContext.Current.CancellationToken;
        await _fixture.AdminApi.ResetMappingsAsync(null, ct);
        await _fixture.AdminApi.PostMappingAsync(new MappingModel
        {
            Request = new RequestModel { Methods = ["GET"], Path = "/gmail/v1/users/me/profile" },
            Response = new ResponseModel { StatusCode = 200, BodyAsJson = new { emailAddress = "user@gmail.com" } }
        }, ct);

        await using var factory = new CustomWebApplicationFactory { WireMockBaseUrl = _fixture.BaseUrl };
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/health", ct);
        using var doc = System.Text.Json.JsonDocument.Parse(await response.Content.ReadAsStringAsync(ct));
        var root = doc.RootElement;

        // Characterization for the Python port: exact contract of the diagnostic body.
        Assert.Equal("Degraded", root.GetProperty("status").GetString());
        Assert.True(root.GetProperty("totalDurationMs").GetDouble() >= 0);
        var checks = root.GetProperty("checks").EnumerateArray().ToList();
        Assert.Equal(["gmail", "watch-renewal"], checks.Select(c => c.GetProperty("name").GetString()).Order());
        var gmail = checks.Single(c => c.GetProperty("name").GetString() == "gmail");
        Assert.Equal("Healthy", gmail.GetProperty("status").GetString());
        Assert.Equal("Gmail API reachable and credentials valid.", gmail.GetProperty("description").GetString());
        Assert.Equal(System.Text.Json.JsonValueKind.Null, gmail.GetProperty("error").ValueKind);
        var watch = checks.Single(c => c.GetProperty("name").GetString() == "watch-renewal");
        Assert.Equal("Degraded", watch.GetProperty("status").GetString());
    }
}
