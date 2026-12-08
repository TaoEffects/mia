<script lang="ts">let { name }: {name: string} = $props();</script>
<span class="name-box"><span class="name serif">{name}</span></span>
<style>
	.name-box {
		display: flex;
		align-items: center;
		justify-content: center;
		height: 1.2em;
	}
	.name-box { min-width: 0; }
	.name {
		min-width: 0;
		line-height: 1;
		/* Centre the full letter height, including capitals; centring on the x-height lifts the name too high.
		   Padding keeps capitals and the dot of the i clear of the ellipsis' overflow. */
		text-box: trim-both cap alphabetic;
		padding-block: 0.4em;
		margin-block: -0.4em;
		font-size: inherit;
		font-weight: 500;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	@supports not (text-box: trim-both cap alphabetic) {
		.name {
			/* @fontsource-variable/newsreader/files/newsreader-latin-opsz-normal.woff2:
			   head.unitsPerEm=2000, hhea ascent=1470, descent=-530, lineGap=0,
			   OS/2.sCapHeight=1340. line-height:1 = (1470+530)/2000.
			   Trim (ascent-capHeight)/units above, -descent/units below. */
			padding-block: 0;
			margin-top: -0.065em;
			margin-bottom: -0.265em;
		}
	}
</style>
