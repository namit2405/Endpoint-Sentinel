import { Button } from "@/components/ui/button";

export function EndpointLoadError({ hasLoaded, retry }: {
  hasLoaded: boolean;
  retry: () => void;
}) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border p-4 text-sm">
      <p>{hasLoaded
        ? "Endpoint data could not be refreshed. Showing the last successful refresh."
        : "Endpoint data could not be loaded."}</p>
      <Button type="button" variant="outline" size="sm" onClick={retry}>Retry</Button>
    </div>
  );
}
