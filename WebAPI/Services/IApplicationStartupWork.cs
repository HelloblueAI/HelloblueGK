namespace HB_NLP_Research_Lab.WebAPI.Services;

public interface IApplicationStartupWork
{
    Task RunAsync(WebApplication app, CancellationToken cancellationToken = default);
}
