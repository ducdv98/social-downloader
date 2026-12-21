import { generateIconModule } from '../../scripts/icon-nodes.mjs';

describe('generateIconModule', () => {
  it('keeps the selected drawing paths in order and drops the invisible background', () => {
    const source = generateIconModule(['check'], {
      check: [
        ['path', { stroke: 'none', d: 'M0 0h24v24H0z', fill: 'none' }],
        ['path', { d: 'M1 2h3' }],
        ['path', { d: 'M4 5v6' }],
      ],
      unused: [['path', { d: 'M7 8h9' }]],
    });
    expect(source).toMatch(/M1 2h3[\s\S]*M4 5v6/);
    expect(source).not.toContain('M0 0h24v24H0z');
    expect(source).not.toContain('unused');
  });

  it('reports a missing icon by name', () => {
    expect(() => generateIconModule(['missing'], {})).toThrow(/unknown.*missing/i);
  });

  it('rejects nodes the component cannot render', () => {
    expect(() => generateIconModule(['example'], { example: [['circle', { r: '3' }]] })).toThrow(
      /circle.*example/,
    );
  });
});
