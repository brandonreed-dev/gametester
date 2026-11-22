#include "Modules/ModuleManager.h"

DEFINE_LOG_CATEGORY_STATIC(LogGameTesterTelemetry, Log, All);

class FGameTesterTelemetryModule : public IModuleInterface
{
public:
    virtual void StartupModule() override
    {
        UE_LOG(LogGameTesterTelemetry, Log, TEXT("GameTester telemetry loaded"));
    }

    virtual void ShutdownModule() override
    {
        UE_LOG(LogGameTesterTelemetry, Log, TEXT("GameTester telemetry unloaded"));
    }
};

IMPLEMENT_MODULE(FGameTesterTelemetryModule, GameTesterTelemetry)
