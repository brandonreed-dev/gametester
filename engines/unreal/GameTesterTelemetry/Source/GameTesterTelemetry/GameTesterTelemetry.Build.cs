using UnrealBuildTool;

public class GameTesterTelemetry : ModuleRules
{
    public GameTesterTelemetry(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = ModuleRules.PCHUsageMode.UseExplicitOrSharedPCHs;

        PublicDependencyModuleNames.AddRange(
            new string[]
            {
                "Core",
                "CoreUObject",
                "Engine",
                "InputCore",
                "DeveloperSettings"
            });

        PrivateDependencyModuleNames.AddRange(
            new string[]
            {
                "Sockets"
            });
    }
}
