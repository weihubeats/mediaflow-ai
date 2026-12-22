import * as React from "react";

import { cn } from "@/lib/utils";

export function Input({ className, ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "h-8 w-full rounded-md border border-border bg-white px-2.5 text-[13px] outline-none transition-colors",
        "placeholder:text-muted focus:border-primary disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export const Textarea = React.forwardRef<
  HTMLTextAreaElement,
  React.TextareaHTMLAttributes<HTMLTextAreaElement>
>(function Textarea({ className, ...props }, ref) {
  return (
    <textarea
      ref={ref}
      className={cn(
        "w-full rounded-md border border-border bg-white px-2.5 py-1.5 text-[13px] outline-none transition-colors",
        "placeholder:text-muted focus:border-primary disabled:opacity-50 resize-y",
        className,
      )}
      {...props}
    />
  );
});

export function Select({ className, ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "h-8 w-full rounded-md border border-border bg-white px-2 text-[13px] outline-none cursor-pointer",
        "focus:border-primary disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export function Checkbox({ className, ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      type="checkbox"
      className={cn("h-4 w-4 accent-[var(--color-primary)] cursor-pointer", className)}
      {...props}
    />
  );
}
