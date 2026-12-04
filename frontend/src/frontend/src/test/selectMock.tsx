import { Children, isValidElement, type ReactNode } from "react";

type TriggerProps = { id?: string; "aria-label"?: string; disabled?: boolean };

export function SelectTrigger(_props: TriggerProps) {
  return null;
}

export function SelectContent({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

export function SelectValue() {
  return null;
}

export function SelectItem({ value, children }: { value: string; children: ReactNode }) {
  return <option value={value}>{children}</option>;
}

// The browser's native select models the same controlled value contract in jsdom.
export function Select({
  children, value, onValueChange, disabled,
}: {
  children: ReactNode;
  value: string;
  onValueChange?: (value: string) => void;
  disabled?: boolean;
}) {
  const elements = Children.toArray(children);
  const trigger = elements.find(
    (child) => isValidElement<TriggerProps>(child) && child.type === SelectTrigger,
  );
  const triggerProps = isValidElement<TriggerProps>(trigger) ? trigger.props : {};
  return (
    <select
      id={triggerProps.id}
      aria-label={triggerProps["aria-label"]}
      disabled={disabled || triggerProps.disabled}
      value={value}
      onChange={(event) => onValueChange?.(event.target.value)}
    >
      {elements.filter((child) => isValidElement(child) && child.type === SelectContent)}
    </select>
  );
}
