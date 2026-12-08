using HB_NLP_Research_Lab.WebAPI.Services;

namespace HB_NLP_Research_Lab.WebAPI.Middleware;

public sealed class StartupReadinessMiddleware
{
    private const int RetryAfterSeconds = 5;
    private readonly RequestDelegate _next;
    private readonly StartupReadinessState _readiness;

    public StartupReadinessMiddleware(RequestDelegate next, StartupReadinessState readiness)
    {
        _next = next;
        _readiness = readiness;
    }

    public async Task InvokeAsync(HttpContext context)
    {
        if (_readiness.IsReady || IsLivenessHealthRequest(context.Request.Path))
        {
            await _next(context);
            return;
        }

        context.Response.StatusCode = StatusCodes.Status503ServiceUnavailable;
        context.Response.Headers.RetryAfter = RetryAfterSeconds.ToString();
        await context.Response.WriteAsync("Service is starting");
    }

    public static bool IsLivenessHealthRequest(PathString path) =>
        path.Equals("/Health", StringComparison.OrdinalIgnoreCase);
}

public static class StartupReadinessMiddlewareExtensions
{
    public static IApplicationBuilder UseStartupReadiness(this IApplicationBuilder app) =>
        app.UseMiddleware<StartupReadinessMiddleware>();
}
