import React, {cloneElement, useId, useRef} from 'react';

const classes = (...names) => names.filter(Boolean).join(' ');
const unit = size => typeof size === 'number' ? `${size * .25}rem` : size;
const alignments = {start:'flex-start', end:'flex-end', center:'center', stretch:'stretch', between:'space-between'};
const widths = width => width == null ? {} : {width:unit(width)};

export function Theme({children}) {
    return <div className="sds-theme">{children}</div>;
}

export function Stack({as:Tag = 'div', direction = 'vertical', align, justify, wrap, gap,
                       hAlign, vAlign, className, width, style, ...props}) {
    const row = direction === 'horizontal';
    return <Tag {...props} className={classes('sds-stack', row && 'sds-row', className)}
        style={{gap:unit(gap), alignItems:alignments[align || (row ? vAlign : hAlign)],
            justifyContent:alignments[justify || (row ? hAlign : vAlign)], flexWrap:wrap,
            ...widths(width), ...style}}/>;
}
export const VStack = props => <Stack {...props}/>;
export const HStack = props => <Stack direction="horizontal" {...props}/>;

export function Text({as:Tag = 'span', type, size, weight, color, display, className, style, ...props}) {
    const small = type === 'label' || size === 'sm' || size === 'xs';
    const strong = weight === 'semibold' || weight === 'bold';
    const font = small ? (strong ? 'small-strong' : 'small') : (strong ? 'strong' : 'base');
    return <Tag {...props} className={classes('sds-text', `text-body-${font}`, color && `sds-text-${color}`, className)}
        style={{display, ...style}}/>;
}

export function Heading({level = 2, size, className, ...props}) {
    const Tag = `h${level}`;
    return <Tag {...props} className={classes('sds-heading', size && `sds-heading-${size}`, className)}/>;
}

export function Card({children, padding, width, className, style, ...props}) {
    return <div {...props} className={classes('sds-card', className)} style={{padding:unit(padding), ...widths(width), ...style}}>
        {children}
    </div>;
}

const variants = {primary:'primary', secondary:'neutral', ghost:'subtle', danger:'danger-primary'};
export function Button({label, children, type = 'button', variant = 'primary', size, width, icon, isLoading,
                        isDisabled, isSelected, disabled, className, style, onClick, clickAction, ...props}) {
    const inactive = disabled || isDisabled || isLoading;
    return <button {...props} type={type} data-variant={variant} data-disabled={inactive || undefined} onClick={onClick || clickAction}
        aria-busy={isLoading || undefined} aria-disabled={inactive || undefined}
        aria-pressed={isSelected} disabled={inactive}
        className={classes('button', 'sds-button', `button-size-${size === 'sm' || size === 'xs' ? 'small' : 'medium'}`,
            `button-variant-${variants[variant] || 'neutral'}`, className)} style={{...widths(width), ...style}}>
        {icon}{label ?? children}
    </button>;
}

export function IconButton({label, icon, ...props}) {
    return <Button {...props} aria-label={label} title={label} icon={icon}/>;
}

const glyphs = {
    chevronLeft:'M15 18l-6-6 6-6', chevronRight:'M9 18l6-6-6-6',
    info:'M12 11v5m0-8h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
    microphone:'M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0V5Zm-3 6a6 6 0 0 0 12 0m-6 6v4m-3 0h6',
};
export function Icon({icon:Glyph, size, ...props}) {
    const base = {width:size === 'sm' ? 16 : 20, height:size === 'sm' ? 16 : 20, 'aria-hidden':true, ...props};
    if (typeof Glyph === 'function') return <Glyph {...base}/>;
    return glyphs[Glyph] ? <svg {...base} viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={glyphs[Glyph]}/></svg> : null;
}

function Field({as:Control = 'input', label, description, status, htmlName, id:givenId, value,
                size, isDisabled, isReadOnly, isLabelHidden, onChange, className, controlClassName,
                children, ref, ...props}) {
    const fallback = useId();
    const id = givenId ?? fallback;
    const message = status?.message || description;
    return <div className={classes('sds-field', className)}>
        {label && <label className={isLabelHidden ? 'sds-sr-only' : undefined} htmlFor={id}>{label}</label>}
        <Control {...props} id={id} ref={ref} name={htmlName ?? props.name} value={value}
            disabled={isDisabled || props.disabled} data-disabled={(isDisabled || props.disabled) || undefined}
            readOnly={isReadOnly || props.readOnly} aria-invalid={status?.type === 'error' || undefined}
            aria-describedby={message ? id + '-help' : props['aria-describedby']}
            data-invalid={status?.type === 'error' || undefined}
            onChange={event => onChange?.(event.currentTarget.value)}
            className={classes('input', size === 'sm' && 'sds-field-small', controlClassName)}>{children}</Control>
        {message && <small id={id + '-help'} className={status?.type === 'error' ? 'sds-field-error' : ''}>{message}</small>}
    </div>;
}
export const TextInput = props => <Field {...props}/>;
export const TextArea = props => <Field {...props} as="textarea"/>;
export function Selector({options, ...props}) {
    return <Field {...props} as="select">{(options || []).map(option =>
        <option key={option.value} value={option.value} disabled={option.isDisabled}>{option.label}</option>)}</Field>;
}

export function CheckboxInput({label, description, isChecked, isSelected, checked, onChange, isDisabled, htmlName, ...props}) {
    return <label className="sds-checkbox">
        <input {...props} type="checkbox" name={htmlName ?? props.name} disabled={isDisabled}
            checked={isChecked ?? isSelected ?? checked} onChange={event => onChange?.(event.currentTarget.checked)}/>
        <span>{label}{description && <small>{description}</small>}</span>
    </label>;
}
export function FileInput({label, description, placeholder, value, onChange, maxSize, isDisabled, accept}) {
    const control = useRef(null);
    return <div className="sds-field">
        <label>{label}<input className="input" type="file" ref={control} aria-label={label}
            accept={accept} disabled={isDisabled} onChange={event => {
                const file = event.currentTarget.files[0];
                if (file && maxSize && file.size > maxSize) {
                    event.currentTarget.setCustomValidity(description || 'This file is too large.');
                    event.currentTarget.reportValidity();
                    event.currentTarget.value = '';
                    event.currentTarget.setCustomValidity('');
                } else onChange(file ?? null);
            }}/></label>
        {value && <button type="button" onClick={() => {control.current.value=''; onChange(null);}}>{placeholder}</button>}
        {description && <small>{description}</small>}
    </div>;
}

export const ProgressBar = ({label, value, max, hasValueLabel, isLabelHidden, ...props}) =>
    <div {...props}>{!isLabelHidden && <span>{label}</span>}<progress value={value} max={max} aria-label={label}/>
        {hasValueLabel && <span aria-hidden="true">{value} / {max}</span>}</div>;
export const Link = ({className, ...props}) => <a {...props} className={classes('text-body-link', 'link', className)}/>;

export const ChatMessageList = props => <Stack {...props}/>;
export const ChatMessage = ({sender, ...props}) => <div {...props} className={`sds-message sds-message-${sender}`}/>;
export const ChatMessageBubble = props => <div {...props} className="sds-bubble"/>;
export function ChatComposerInput({label, hasHistory, ...props}) {
    return <textarea {...props} rows={2} className="input" aria-label={label}/>;
}
export function ChatComposer({value, onChange, onSubmit, isDisabled, input, sendButton}) {
    const submit = () => { if (!isDisabled && !sendButton && value.trim()) onSubmit(value); };
    return <form className="sds-composer" onSubmit={event => {event.preventDefault(); submit();}}>
        {cloneElement(input, {value, disabled:isDisabled, onChange:event => onChange(event.currentTarget.value),
            onKeyDown(event) {
                input.props.onKeyDown?.(event);
                if (!event.defaultPrevented && event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    submit();
                }
            }})}
        {sendButton ?? <Button type="submit" size="sm" label={document.documentElement.lang === 'ko' ? '보내기' : 'Send'}
            isDisabled={isDisabled || !value.trim()}/>}
    </form>;
}
