import { cn } from 'cn'
import * as React from 'react'

const cellInset = 'px-2 first:pl-(--table-inset) last:pr-(--table-inset)'

// 표 양쪽의 초점 테두리가 스크롤 상자에 잘리지 않도록 여백을 둔다.
function Table({ className, flush, ...props }: React.ComponentProps<'table'> & { flush?: boolean }) {
  return (
    <div
      data-slot="table-container"
      className={cn(
        'relative overflow-x-auto',
        flush ? '-mx-1 px-1 [--table-inset:0px]' : 'w-full [--table-inset:--spacing(4)]',
      )}
    >
      <table data-slot="table" className={cn('w-full caption-bottom text-sm', className)} {...props} />
    </div>
  )
}

function TableHeader({ className, ...props }: React.ComponentProps<'thead'>) {
  return <thead data-slot="table-header" className={cn('[&_tr]:border-b', className)} {...props} />
}

function TableBody({ className, ...props }: React.ComponentProps<'tbody'>) {
  return <tbody data-slot="table-body" className={cn('[&_tr:last-child]:border-0', className)} {...props} />
}

function TableRow({ className, ...props }: React.ComponentProps<'tr'>) {
  return (
    <tr
      data-slot="table-row"
      className={cn(
        'hover:bg-muted/50 has-aria-expanded:bg-muted/50 data-[state=selected]:bg-muted border-b transition-colors',
        className,
      )}
      {...props}
    />
  )
}

function TableHead({ className, ...props }: React.ComponentProps<'th'>) {
  return (
    <th
      data-slot="table-head"
      className={cn('text-foreground h-10 text-left align-middle font-medium whitespace-nowrap', cellInset, className)}
      {...props}
    />
  )
}

function TableCell({ className, ...props }: React.ComponentProps<'td'>) {
  return (
    <td data-slot="table-cell" className={cn('py-2 align-middle whitespace-nowrap', cellInset, className)} {...props} />
  )
}

export { Table, TableBody, TableCell, TableHead, TableHeader, TableRow }
